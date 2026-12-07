"""隐私字段分级：哪些字段可进模型、哪些只能留在本机。

评审意见（2026-12-06）落地：
- "现在用假数据"不是上线后的隐私保障；接模型前必须先定字段分级；
- 审计日志默认不记合同全文、考勤明细，只记摘要/哈希；
- ERP 只读只能防误写，防不了"读得太多"——所以给模型的数据必须先过滤。

三级定义：
- MODEL_OK（可进模型）：业务标识、产品目录、数量、日期、聚合数字等；
- MASKED（脱敏后可进）：人名、客户名——换成稳定假名（如 客户#a1b2c3）后才可进；
- LOCAL_ONLY（只留本机）：合同全文、打卡明细、金额、联系方式、备注等。

默认策略（两处不同，勿混淆）：
- 给模型的数据（filter_for_model）：未知字段一律按 LOCAL_ONLY 处理（严格）；
- 本地审计日志（summarize_for_log）：日志本身留在本机，只对已知敏感字段
  和过长内容做摘要/哈希，其余短字段保留，保证审计可用性。
"""
import hashlib
import json

MODEL_OK = "model_ok"
MASKED = "masked"
LOCAL_ONLY = "local_only"

FIELD_TIERS: dict[str, str] = {
    # ---- 可进模型：业务标识 / 产品目录 / 聚合 ----
    "order_no": MODEL_OK, "bill_no": MODEL_OK, "work_order_no": MODEL_OK,
    "source_order_no": MODEL_OK, "order_version": MODEL_OK,
    "product_code": MODEL_OK, "product_model": MODEL_OK, "product_name": MODEL_OK,
    "product_spec": MODEL_OK, "spec": MODEL_OK, "model": MODEL_OK, "code": MODEL_OK,
    "qty": MODEL_OK, "delivery_date": MODEL_OK, "bill_date": MODEL_OK,
    "status": MODEL_OK, "order_status": MODEL_OK, "tool": MODEL_OK,
    "employee_id": MODEL_OK,  # 工号可进，姓名不可
    "count": MODEL_OK, "total": MODEL_OK, "lines": MODEL_OK,
    "mapping": MODEL_OK, "old_model": MODEL_OK, "new_model": MODEL_OK,
    "month": MODEL_OK, "year": MODEL_OK,
    "workdays_present": MODEL_OK, "absent_days": MODEL_OK,
    "late_count": MODEL_OK, "late_minutes": MODEL_OK,
    "early_count": MODEL_OK, "overtime_minutes": MODEL_OK,
    "missing": MODEL_OK, "complete": MODEL_OK,
    # ---- 脱敏后可进：人名 / 客户名 ----
    "employee_name": MASKED, "customer": MASKED, "partner_name": MASKED,
    "buyer": MASKED, "seller": MASKED,
    # ---- 只留本机：全文 / 明细 / 金额 / 联系方式 ----
    "contract_text": LOCAL_ONLY, "text": LOCAL_ONLY,  # 合同全文
    "ts": LOCAL_ONLY, "punch_time": LOCAL_ONLY, "punches": LOCAL_ONLY,  # 考勤明细
    "unit_price_cent": LOCAL_ONLY, "amount_cent": LOCAL_ONLY,
    "total_amount_cent": LOCAL_ONLY, "unit_price": LOCAL_ONLY, "price": LOCAL_ONLY,
    "remark": LOCAL_ONLY,  # 备注内容不可控，默认不进模型
    "phone": LOCAL_ONLY, "mobile": LOCAL_ONLY, "email": LOCAL_ONLY,
    "address": LOCAL_ONLY, "id_card": LOCAL_ONLY, "bank_account": LOCAL_ONLY,
    "salary": LOCAL_ONLY, "batch_no": LOCAL_ONLY,
}

# 后缀兜底规则（精确匹配优先）：金额一律只留本机；*name 默认脱敏
_SUFFIX_TIERS = (
    ("_cent", LOCAL_ONLY),
    ("_name", MASKED),
)

LONG_TEXT_LIMIT = 200   # 审计日志里超过此长度的字符串只记摘要+哈希
LONG_LIST_LIMIT = 5     # 审计日志里超过此长度的列表只记条数+哈希


def classify_field(name: str) -> str:
    """字段分级。未知字段默认 LOCAL_ONLY（给模型时严格）。"""
    if name in FIELD_TIERS:
        return FIELD_TIERS[name]
    for suffix, tier in _SUFFIX_TIERS:
        if name.endswith(suffix):
            return tier
    return LOCAL_ONLY


def _hash(value) -> str:
    raw = value if isinstance(value, str) else json.dumps(
        value, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def mask_value(field: str, value) -> str:
    """把人名/客户名换成稳定假名：同值同假名，便于模型侧关联，但不暴露原文。"""
    prefix = "客户" if field in ("customer", "partner_name", "buyer", "seller") else "人员"
    return f"{prefix}#{_hash(str(value))[:6]}"


def filter_for_model(payload):
    """把任意结构过滤成可安全交给模型的数据：LOCAL_ONLY 丢弃，MASKED 换假名。"""
    if isinstance(payload, dict):
        out = {}
        for key, value in payload.items():
            tier = classify_field(key)
            if tier == LOCAL_ONLY:
                continue
            if tier == MASKED:
                out[key] = mask_value(key, value)
            else:
                out[key] = filter_for_model(value)
        return out
    if isinstance(payload, list):
        return [filter_for_model(v) for v in payload]
    return payload


def assert_model_safe(payload, _path: str = "") -> None:
    """断言数据中不含 LOCAL_ONLY 字段；有则抛错并列出字段路径。"""
    bad: list[str] = []

    def walk(node, path):
        if isinstance(node, dict):
            for key, value in node.items():
                p = f"{path}.{key}" if path else key
                if classify_field(key) == LOCAL_ONLY:
                    bad.append(p)
                walk(value, p)
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, f"{path}[{i}]")

    walk(payload, _path)
    if bad:
        raise ValueError(f"数据含只留本机字段，禁止交给模型: {bad}")


def summarize_for_log(obj):
    """审计日志脱敏：敏感字段换哈希、长文本记摘要+哈希、长列表记条数+哈希。

    日志文件本身留在本机，所以未知短字段保留（保证审计可用性）；
    但合同全文、考勤明细这类内容绝不原样落盘。
    """
    if isinstance(obj, dict):
        out = {}
        for key, value in obj.items():
            tier = FIELD_TIERS.get(key)  # 日志只认显式分级，未知字段保留
            if tier == LOCAL_ONLY:
                out[key] = {"redacted": True, "sha256": _hash(value)}
            elif tier == MASKED:
                out[key] = mask_value(key, value)
            else:
                out[key] = summarize_for_log(value)
        return out
    if isinstance(obj, list):
        if len(obj) > LONG_LIST_LIMIT:
            return {"count": len(obj), "sha256": _hash(obj)}
        return [summarize_for_log(v) for v in obj]
    if isinstance(obj, str) and len(obj) > LONG_TEXT_LIMIT:
        return {"summary": obj[:50] + "…", "len": len(obj), "sha256": _hash(obj)}
    return obj


def summarize_result_for_log(text: str) -> str:
    """审计日志的 result 摘要：过长时截断并附长度+哈希，绝不记全文。"""
    if len(text) <= LONG_TEXT_LIMIT:
        return text
    return f"{text[:100]}…[len={len(text)} sha256={_hash(text)}]"
