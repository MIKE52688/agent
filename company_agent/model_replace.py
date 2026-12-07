"""读文件夹 + 产品型号替换（高准确率方案）。

准确率保证机制（调研结论 + 豪哥既定规则，缺一不可）：
1. **目录查表**：新旧型号都必须在 ERP 产品目录中存在，目录外一律拒绝——
   模型/代码都不许自由生成型号，只能从目录里选。
2. **整词匹配**：用型号边界匹配，避免把长型号里的子串误替换。
3. **预览确认**：先出预览清单（文件、位置、上下文、旧→新），人工确认后才执行。
4. **备份原件**：执行前把原文件复制到 backup/ 子目录。
5. **回读校验**：替换后重新读文件，确认旧型号清零、新型号数量对得上。
6. **复核队列**：低置信度/歧义候选不自动替换，列出来人工处理。

评审意见（2026-12-06）落地：
- "旧型号清零"不等于替换正确：预览必须逐处列出位置（行号+偏移）和预期次数，
  执行后逐处核对实际替换次数与预期是否一致；
- 确认绑定文件版本：预览时记录每个文件的哈希，执行前重算——
  确认后原文件被改过 → 整单拒绝执行，要求重新预览；
- 范围规则明确：产品明细可换，历史备注默认不动——含备注/历史标记的行
  默认跳过并单独列出（skipped），确需替换必须显式 include_remarks=True。
"""
import hashlib
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from .audit import log_call
from .erp_client import ErpClient

TEXT_SUFFIXES = {".txt", ".md", ".csv", ".json", ".xml", ".html"}

# 行范围标记：命中这些词的行视为"历史备注"，默认不替换（可按真实文件习惯增删）
REMARK_MARKERS = ("备注", "历史", "原型号", "客户原", "注释",
                  "remark", "history", "note")

SCOPE_PRODUCT = "product_detail"  # 产品明细：可替换
SCOPE_REMARK = "remark"           # 历史备注：默认不动


class StalePlanError(Exception):
    """预览已失效：确认后文件被改过，必须重新预览、重新确认。"""


@dataclass
class MatchPos:
    line_no: int      # 1 起
    offset: int       # 在该行内的字符偏移
    context: str      # 命中处前后文（预览给人看）


@dataclass
class ReplaceHit:
    file: str
    old_model: str
    new_model: str
    count: int  # 预期替换次数（预览时数好，执行后逐处核对）
    contexts: list[str] = field(default_factory=list)
    positions: list[MatchPos] = field(default_factory=list)
    file_hash: str = ""  # 预览时文件内容哈希，执行前必须一致
    scope: str = SCOPE_PRODUCT

    @property
    def expected_count(self) -> int:
        return self.count


@dataclass
class ReplacePlan:
    folder: str
    mapping: dict[str, str]
    hits: list[ReplaceHit] = field(default_factory=list)
    skipped: list[ReplaceHit] = field(default_factory=list)  # 备注范围命中，默认不动
    rejected: list[str] = field(default_factory=list)  # 被目录校验拒绝的映射及原因
    file_hashes: dict[str, str] = field(default_factory=dict)
    include_remarks: bool = False

    @property
    def total(self) -> int:
        return sum(h.count for h in self.hits)


def _model_pattern(model: str) -> re.Pattern:
    # 整词匹配：型号前后不能是字母/数字/连字符，避免子串误伤
    return re.compile(r"(?<![A-Za-z0-9\-])" + re.escape(model) + r"(?![A-Za-z0-9\-])")


def _file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _line_scope(line: str) -> str:
    low = line.lower()
    return SCOPE_REMARK if any(m in low for m in REMARK_MARKERS) else SCOPE_PRODUCT


def validate_mapping(mapping: dict[str, str], erp: ErpClient | None = None) -> tuple[dict, list[str]]:
    """目录查表校验：旧、新型号都必须在 ERP 产品目录的 model/code 中。"""
    erp = erp or ErpClient()
    catalog = erp.product_catalog()
    known = {p["model"] for p in catalog if p["model"]} | {p["code"] for p in catalog}
    ok: dict[str, str] = {}
    rejected: list[str] = []
    for old, new in mapping.items():
        if old not in known:
            rejected.append(f"旧型号 {old} 不在产品目录中，拒绝")
        elif new not in known:
            rejected.append(f"新型号 {new} 不在产品目录中，拒绝（绝不自由生成型号）")
        elif old == new:
            rejected.append(f"{old} 与 {new} 相同，无需替换")
        else:
            ok[old] = new
    return ok, rejected


def preview(folder: str | Path, mapping: dict[str, str],
            erp: ErpClient | None = None, actor: str = "system",
            include_remarks: bool = False) -> ReplacePlan:
    """扫描文件夹生成预览，不修改任何文件。

    每处命中都记录位置（行号+偏移）与预期次数，并记录文件哈希；
    备注范围的命中默认进 skipped，不参与替换（include_remarks=True 才纳入）。
    """
    started = time.time()
    folder = Path(folder)
    ok_mapping, rejected = validate_mapping(mapping, erp)
    plan = ReplacePlan(folder=str(folder), mapping=ok_mapping, rejected=rejected,
                       include_remarks=include_remarks)
    patterns = {old: _model_pattern(old) for old in ok_mapping}
    for path in sorted(folder.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        if "backup" in path.parts:
            continue
        fhash = _file_hash(path)
        text = path.read_text(encoding="utf-8", errors="ignore")
        # (old, scope) -> positions
        found: dict[tuple[str, str], list[MatchPos]] = {}
        for line_no, line in enumerate(text.splitlines(), start=1):
            scope = _line_scope(line)
            for old, pat in patterns.items():
                for m in pat.finditer(line):
                    ctx = line[max(0, m.start() - 20): m.end() + 20]
                    found.setdefault((old, scope), []).append(
                        MatchPos(line_no, m.start(), ctx))
        if not found:
            continue
        plan.file_hashes[str(path)] = fhash
        for (old, scope), positions in sorted(found.items()):
            hit = ReplaceHit(
                file=str(path), old_model=old, new_model=ok_mapping[old],
                count=len(positions),
                contexts=[p.context for p in positions[:3]],
                positions=positions, file_hash=fhash, scope=scope)
            if scope == SCOPE_REMARK and not include_remarks:
                plan.skipped.append(hit)
            else:
                plan.hits.append(hit)
    log_call("model_replace.preview", actor,
             {"folder": str(folder), "mapping": mapping},
             f"预览：{plan.total} 处可替换，备注跳过 "
             f"{sum(h.count for h in plan.skipped)} 处，拒绝 {len(rejected)} 条",
             started_at=started)
    return plan


def apply(plan: ReplacePlan, confirmed: bool = False, actor: str = "system") -> dict:
    """执行已确认的替换计划：核文件哈希 → 备份 → 按范围替换 → 逐处核对次数+回读校验。

    未确认直接拒绝；确认后任一文件被改过（哈希不一致）整单拒绝，一个字都不改。
    """
    if not confirmed:
        raise PermissionError("型号替换必须经人工确认预览后才能执行")
    started = time.time()
    # 1) 文件版本核对：预览后被改过的文件，整单拒绝
    for fpath, expected_hash in plan.file_hashes.items():
        if _file_hash(Path(fpath)) != expected_hash:
            log_call("model_replace.apply", actor,
                     {"folder": plan.folder, "mapping": plan.mapping},
                     f"拒绝执行：文件 {fpath} 在预览后被修改，预览失效",
                     confirmed_by_human=True, ok=False, started_at=started)
            raise StalePlanError(
                f"文件 {fpath} 在预览后被修改，预览已失效，请重新预览并确认")
    # 2) 备份 + 按行范围替换（备注行默认不动）
    backup_dir = Path(plan.folder) / "backup"
    backup_dir.mkdir(parents=True, exist_ok=True)
    expected: dict[str, dict[str, int]] = {}  # file -> old_model -> 预期次数
    for hit in plan.hits:
        expected.setdefault(hit.file, {})[hit.old_model] = hit.expected_count
    files_done: dict[str, dict] = {}
    for fpath, exp in expected.items():
        path = Path(fpath)
        shutil.copy2(path, backup_dir / path.name)
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines(keepends=True)
        actual: dict[str, int] = {old: 0 for old in exp}
        new_lines = []
        for line in lines:
            if _line_scope(line) == SCOPE_REMARK and not plan.include_remarks:
                new_lines.append(line)  # 历史备注默认不动
                continue
            for old in exp:
                line, n = _model_pattern(old).subn(plan.mapping[old], line)
                actual[old] += n
            new_lines.append(line)
        path.write_text("".join(new_lines), encoding="utf-8")
        files_done[fpath] = {"replaced": sum(actual.values()),
                             "expected": exp, "actual": actual, "verified": False}
    # 3) 回读校验：次数与预期一致 + 可替换范围旧型号清零（备注行允许保留）
    for fpath, info in files_done.items():
        lines = Path(fpath).read_text(encoding="utf-8", errors="ignore").splitlines()
        counts_ok = info["actual"] == info["expected"]
        cleared = all(
            not _model_pattern(old).search(line)
            for line in lines
            if plan.include_remarks or _line_scope(line) != SCOPE_REMARK
            for old in info["expected"]
        )
        info["verified"] = counts_ok and cleared
    log_call("model_replace.apply", actor,
             {"folder": plan.folder, "mapping": plan.mapping},
             f"替换完成：{ {k: v['replaced'] for k, v in files_done.items()} }",
             confirmed_by_human=True, started_at=started)
    return files_done
