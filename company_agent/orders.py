"""客户订单 → 加工单自动生成。

规则：
- 只从 ERP 读订单（只读），生成加工单草稿文件，不直接写 ERP；
- 幂等：同一订单号重复生成返回同一份草稿（加工单号由订单号确定性派生）；
- 校验：产品必须在 ERP 目录中、数量 > 0、交期不早于下单日；校验不过整单拒绝并说明原因；
- 金额一律以"分"为整数计算，避免浮点误差。

评审意见（2026-12-06）落地——草稿绑定订单版本：
- 草稿生成时把订单内容（订单头+明细）哈希成 order_version 存进草稿；
- 提交确认（confirm_work_order）前重新读订单重算哈希比对：
  订单改了（数量/明细/交期等）或已撤销/删除 → 旧草稿自动失效（invalidated），
  必须重新生成、重新确认，绝不拿旧草稿直接过账；
- 缺字段（客户/交期）直接拒绝生成，缺什么说清楚。
"""
import hashlib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path

from .audit import log_call
from .config import OUT_DIR
from .erp_client import ErpClient

# 订单状态里表示已撤销/作废的取值（中英文都认）
CANCELLED_STATUSES = {
    "cancelled", "canceled", "void", "voided", "closed_cancel",
    "已撤销", "已作废", "撤销", "作废",
}


@dataclass
class WorkOrderLine:
    product_code: str
    product_name: str
    product_model: str
    spec: str
    qty: float
    remark: str = ""


@dataclass
class WorkOrder:
    work_order_no: str
    source_order_no: str
    customer: str
    delivery_date: str
    lines: list[WorkOrderLine] = field(default_factory=list)
    status: str = "draft"  # draft -> confirmed；订单变化/撤销 -> invalidated
    order_version: str = ""  # 生成时订单内容的哈希，确认前必须复核
    invalid_reason: str = ""

    def to_dict(self) -> dict:
        return {
            "work_order_no": self.work_order_no,
            "source_order_no": self.source_order_no,
            "customer": self.customer,
            "delivery_date": self.delivery_date,
            "status": self.status,
            "order_version": self.order_version,
            "invalid_reason": self.invalid_reason,
            "lines": [vars(l) for l in self.lines],
        }


class ValidationError(Exception):
    pass


class StaleDraftError(Exception):
    """草稿已失效：订单在草稿生成后被修改或撤销，必须重新生成并确认。"""


def _order_cancelled(order: dict) -> bool:
    return any(str(order.get(k) or "").strip().lower() in CANCELLED_STATUSES
               for k in ("status", "order_status"))


def compute_order_version(order: dict, items: list[dict]) -> str:
    """订单版本指纹：对影响加工单的订单头+明细字段做规范化哈希。"""
    payload = {
        "bill_no": order.get("bill_no"),
        "bill_date": order.get("bill_date"),
        "status": order.get("status"),
        "order_status": order.get("order_status"),
        "partner_id": order.get("partner_id"),
        "delivery_date": order.get("delivery_date"),
        "total_amount_cent": order.get("total_amount_cent"),
        "items": sorted(
            ({
                "product_code": it.get("product_code"),
                "product_name": it.get("product_name"),
                "product_model": it.get("product_model"),
                "product_spec": it.get("product_spec"),
                "qty": it.get("qty"),
                "unit_price_cent": it.get("unit_price_cent"),
                "amount_cent": it.get("amount_cent"),
                "batch_no": it.get("batch_no"),
                "remark": it.get("remark"),
            } for it in items),
            key=lambda d: (str(d["product_code"]), str(d["batch_no"]), str(d["remark"])),
        ),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _fetch_order(order_no: str, erp: ErpClient) -> tuple[dict, list[dict]]:
    orders = [o for o in erp.sales_orders() if o["bill_no"] == order_no]
    if not orders:
        raise ValidationError(f"ERP 中找不到销售订单: {order_no}")
    order = orders[0]
    return order, erp.sales_order_items(order["id"])


def make_work_order(order_no: str, erp: ErpClient | None = None,
                    actor: str = "system") -> WorkOrder:
    started = time.time()
    erp = erp or ErpClient()
    order, items = _fetch_order(order_no, erp)
    if _order_cancelled(order):
        raise ValidationError(f"订单 {order_no} 已撤销/作废，不能生成加工单")
    if not items:
        raise ValidationError(f"订单 {order_no} 没有明细行")

    customer = erp.partner_name(order["partner_id"])
    if not customer:
        raise ValidationError(f"订单 {order_no} 缺字段：客户")
    if not order["delivery_date"]:
        raise ValidationError(f"订单 {order_no} 缺字段：交期")

    catalog_codes = {p["code"] for p in erp.product_catalog()}
    lines: list[WorkOrderLine] = []
    for it in items:
        if it["product_code"] not in catalog_codes:
            raise ValidationError(f"产品 {it['product_code']} 不在 ERP 产品目录中（或已停用）")
        if it["qty"] <= 0:
            raise ValidationError(f"产品 {it['product_code']} 数量必须 > 0")
        lines.append(WorkOrderLine(
            product_code=it["product_code"],
            product_name=it["product_name"],
            product_model=it["product_model"],
            spec=it["product_spec"],
            qty=it["qty"],
            remark=it["remark"],
        ))
    if order["delivery_date"] < order["bill_date"]:
        raise ValidationError("交期早于下单日，请人工核对")

    wo = WorkOrder(
        work_order_no=f"WO-{order_no}",  # 确定性派生 = 天然幂等
        source_order_no=order_no,
        customer=customer,
        delivery_date=order["delivery_date"],
        lines=lines,
        order_version=compute_order_version(order, items),
    )
    log_call("orders.make_work_order", actor,
             {"order_no": order_no, "order_version": wo.order_version},
             f"加工单草稿 {wo.work_order_no}，{len(lines)} 行", started_at=started)
    return wo


def check_draft_fresh(wo: WorkOrder, erp: ErpClient | None = None) -> tuple[bool, str]:
    """复核草稿是否仍与当前订单一致。返回 (是否新鲜, 失效原因)。"""
    erp = erp or ErpClient()
    try:
        order, items = _fetch_order(wo.source_order_no, erp)
    except ValidationError:
        return False, f"订单 {wo.source_order_no} 已不存在（可能已撤单/删除）"
    if _order_cancelled(order):
        return False, f"订单 {wo.source_order_no} 已撤销/作废"
    if compute_order_version(order, items) != wo.order_version:
        return False, f"订单 {wo.source_order_no} 内容已变更（数量/明细/交期等），旧草稿失效"
    return True, ""


def confirm_work_order(wo: WorkOrder, erp: ErpClient | None = None,
                       actor: str = "system") -> WorkOrder:
    """人工确认加工单草稿。确认前必须复核订单版本；订单变了/撤了 → 草稿失效并报错。"""
    started = time.time()
    fresh, reason = check_draft_fresh(wo, erp)
    if not fresh:
        wo.status = "invalidated"
        wo.invalid_reason = reason
        log_call("orders.confirm_work_order", actor,
                 {"order_no": wo.source_order_no, "order_version": wo.order_version},
                 f"草稿失效：{reason}", confirmed_by_human=True, ok=False,
                 started_at=started)
        raise StaleDraftError(reason + "，请重新生成加工单并重新确认")
    wo.status = "confirmed"
    wo.invalid_reason = ""
    log_call("orders.confirm_work_order", actor,
             {"order_no": wo.source_order_no, "order_version": wo.order_version},
             f"加工单 {wo.work_order_no} 已确认", confirmed_by_human=True,
             started_at=started)
    return wo


def save_work_order(wo: WorkOrder, out_dir: Path = OUT_DIR) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{wo.work_order_no}.json"
    path.write_text(json.dumps(wo.to_dict(), ensure_ascii=False, indent=2),
                    encoding="utf-8")
    return path
