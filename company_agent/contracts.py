"""合同模板生成：变量填充 + 缺项清单。

规则（调研结论）：模板变量用 {{变量名}} 标记；缺失的变量绝不硬填、
绝不让模型编造，而是保留 {{变量名}} 原样并输出缺项清单，人工补齐后再出终稿。
"""
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from .audit import log_call
from .config import OUT_DIR

_VAR_RE = re.compile(r"\{\{(\w+)\}\}")


@dataclass
class ContractResult:
    text: str
    missing: list[str] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        return not self.missing


def list_variables(template_text: str) -> list[str]:
    return sorted(set(_VAR_RE.findall(template_text)))


def fill_contract(template_text: str, fields: dict, actor: str = "system") -> ContractResult:
    started = time.time()
    missing: list[str] = []

    def repl(m: re.Match) -> str:
        key = m.group(1)
        val = fields.get(key)
        if val is None or (isinstance(val, str) and not val.strip()):
            missing.append(key)
            return m.group(0)  # 保留占位符，绝不硬填
        return str(val)

    text = _VAR_RE.sub(repl, template_text)
    result = ContractResult(text=text, missing=sorted(set(missing)))
    log_call("contracts.make_contract", actor,
             {"fields": sorted(fields.keys())},
             f"合同草稿生成，缺项 {result.missing}", started_at=started)
    return result


def save_contract(result: ContractResult, name: str, out_dir: Path = OUT_DIR) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{name}.txt"
    path.write_text(result.text, encoding="utf-8")
    return path
