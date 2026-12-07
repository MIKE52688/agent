"""审计日志：每一次工具调用都记录入参、出参、耗时、调用人、是否人工确认。

调研结论：没有审计日志的 Agent 项目在制造业过不了 IT 与合规评审。

评审意见（2026-12-06）落地：日志默认不记合同全文、考勤明细——
写入前经 privacy.summarize_for_log 脱敏，敏感字段只记哈希、长文本只记摘要+哈希。
"""
import json
import time
from datetime import datetime, timezone

from .config import AUDIT_LOG
from .privacy import summarize_for_log, summarize_result_for_log


def log_call(tool: str, actor: str, params: dict, result_summary: str,
             confirmed_by_human: bool = False, ok: bool = True,
             started_at: float | None = None) -> None:
    AUDIT_LOG.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "tool": tool,
        "actor": actor,
        "params": summarize_for_log(params),  # 脱敏后再落盘
        "result": summarize_result_for_log(result_summary),
        "confirmed_by_human": confirmed_by_human,
        "ok": ok,
        "elapsed_ms": int((time.time() - started_at) * 1000) if started_at else None,
    }
    with open(AUDIT_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
