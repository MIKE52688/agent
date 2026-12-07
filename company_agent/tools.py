"""工具注册表：把业务能力封装成结构化 schema，供将来模型调用。

调研结论：模型只能选择已注册的工具并填参数，绝不自由拼 SQL/URL；
每个工具声明权限级别（read / draft-write / confirmed-write），写操作必须配人工确认。
"""
from dataclasses import dataclass, field


@dataclass
class ToolSpec:
    name: str
    description: str
    permission: str  # "read" | "draft_write" | "confirmed_write"
    params: dict = field(default_factory=dict)  # name -> {type, required, desc}
    idempotent: bool = False


REGISTRY: dict[str, ToolSpec] = {}


def register(spec: ToolSpec) -> ToolSpec:
    REGISTRY[spec.name] = spec
    return spec


# ---- 考勤 ----
register(ToolSpec(
    name="attendance.import_punches",
    description="导入打卡记录（CSV 文件或设备适配器），落到本地考勤库",
    permission="draft_write",
    params={"source": {"type": "str", "required": True, "desc": "CSV 路径或适配器名"}},
    idempotent=True,  # 按 (员工, 时间, 设备) 去重
))
register(ToolSpec(
    name="attendance.monthly_stats",
    description="按月统计考勤：出勤、迟到、早退、缺勤、加班时长",
    permission="read",
    params={"month": {"type": "str", "required": True, "desc": "YYYY-MM"}},
))

# ---- ERP（只读优先）----
register(ToolSpec(
    name="erp.query_sales_orders",
    description="查询 ERP 销售订单（只读）",
    permission="read",
    params={"status": {"type": "str", "required": False, "desc": "draft/audited/posted"}},
))
register(ToolSpec(
    name="erp.query_product_catalog",
    description="查询 ERP 产品目录（型号替换的唯一事实来源，只读）",
    permission="read",
))

# ---- 单据生成（草稿 + 人工确认）----
register(ToolSpec(
    name="orders.make_work_order",
    description="根据客户订单生成加工单草稿，人工确认后才算数",
    permission="draft_write",
    params={"order_no": {"type": "str", "required": True}},
    idempotent=True,  # 同一订单重复调用返回同一张加工单
))
register(ToolSpec(
    name="contracts.make_contract",
    description="按模板生成合同草稿；缺项列清单，绝不硬填",
    permission="draft_write",
    params={"template": {"type": "str", "required": True},
            "fields": {"type": "dict", "required": True}},
    idempotent=True,
))

# ---- 型号替换（预览 → 确认 → 备份 → 替换）----
register(ToolSpec(
    name="model_replace.preview",
    description="扫描文件夹，找出可替换型号并生成预览（不改文件）",
    permission="read",
    params={"folder": {"type": "str", "required": True},
            "mapping": {"type": "dict", "required": True, "desc": "旧型号 -> 新型号"}},
))
register(ToolSpec(
    name="model_replace.apply",
    description="执行已确认的型号替换：先备份原件，再替换，并回读校验",
    permission="confirmed_write",
    params={"plan_id": {"type": "str", "required": True}},
    idempotent=True,
))
