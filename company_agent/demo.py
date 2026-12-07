"""假数据端到端演示：订单 → 加工单，外加考勤统计、合同生成、型号替换预览。

运行：python3 -m company_agent.demo
"""
from datetime import date

from . import fake_data
from .attendance.adapter import CsvFileAdapter
from .attendance.stats import monthly_stats
from .contracts import fill_contract
from .erp_client import ErpClient
from .model_replace import preview
from .orders import confirm_work_order, make_work_order, save_work_order


def main() -> None:
    paths = fake_data.build_all()
    erp = ErpClient(paths["erp_db"])

    print("=== 1) 订单 → 加工单（端到端）===")
    wo = make_work_order("SO-FAKE-001", erp=erp, actor="demo")
    out = save_work_order(wo)
    print(f"加工单草稿: {wo.work_order_no} 客户={wo.customer} 交期={wo.delivery_date}")
    for line in wo.lines:
        print(f"  - {line.product_code} {line.product_name} 型号={line.product_model} "
              f"规格={line.spec} 数量={line.qty:g}")
    print(f"已保存: {out}（状态 draft，待人工确认）")
    confirm_work_order(wo, erp=erp, actor="demo")  # 确认前自动复核订单版本
    print(f"确认后状态: {wo.status}（订单版本 {wo.order_version[:12]}… 已复核一致）")

    print("\n=== 2) 考勤统计（假数据，2026-12 前两个工作日）===")
    punches = CsvFileAdapter(paths["attendance_csv"]).fetch()
    stats = monthly_stats(punches, 2026, 12,
                          workdays=[date(2026, 12, 1), date(2026, 12, 2)])
    for em in stats:
        print(" ", em.summary)

    print("\n=== 3) 合同模板生成（故意缺一项，看缺项清单）===")
    tpl = paths["contract_template"].read_text(encoding="utf-8")
    result = fill_contract(tpl, {
        "buyer": "假客户甲（虚构）", "seller": "假公司（虚构）",
        "model": "WRNK-131", "qty": "50", "unit_price": "120",
        "delivery_date": "2026-12-20",
        # payment_terms 故意不填
    }, actor="demo")
    print("完整:", result.complete, "| 缺项:", result.missing)

    print("\n=== 4) 型号替换预览（WRNK-131 → WZPK-131；WRN-999 应被目录拒绝）===")
    plan = preview(paths["docs"], {"WRNK-131": "WZPK-131", "WRN-999": "WRN-230"},
                   erp=erp, actor="demo")
    for hit in plan.hits:
        print(f"  命中 {hit.file}: {hit.old_model} -> {hit.new_model} ×{hit.count}"
              f"（位置: {[(p.line_no, p.offset) for p in hit.positions]}）")
    for hit in plan.skipped:
        print(f"  跳过（历史备注默认不动）{hit.file}: {hit.old_model} ×{hit.count}")
    for r in plan.rejected:
        print(f"  拒绝: {r}")
    print("（仅预览，未改文件；执行需人工确认后调 model_replace.apply）")


if __name__ == "__main__":
    main()
