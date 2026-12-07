"""company-agent 骨架测试（全部假数据）。"""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from company_agent import fake_data
from company_agent.attendance.adapter import CsvFileAdapter
from company_agent.attendance.stats import monthly_stats
from company_agent.contracts import fill_contract, list_variables
from company_agent.erp_client import ErpClient
from company_agent.model_replace import apply, preview
from company_agent.orders import ValidationError, make_work_order


def setup_module():
    global PATHS, ERP
    PATHS = fake_data.build_all()
    ERP = ErpClient(PATHS["erp_db"])


def test_order_to_work_order():
    wo = make_work_order("SO-FAKE-001", erp=ERP)
    assert wo.work_order_no == "WO-SO-FAKE-001"
    assert len(wo.lines) == 2
    assert wo.lines[0].product_model == "WRNK-131"
    assert wo.status == "draft"


def test_work_order_idempotent():
    a = make_work_order("SO-FAKE-001", erp=ERP)
    b = make_work_order("SO-FAKE-001", erp=ERP)
    assert a.work_order_no == b.work_order_no


def test_work_order_missing_order():
    try:
        make_work_order("SO-NOPE", erp=ERP)
        assert False, "应抛 ValidationError"
    except ValidationError:
        pass


def test_attendance_stats():
    punches = CsvFileAdapter(PATHS["attendance_csv"]).fetch()
    assert len(punches) == 6
    stats = monthly_stats(punches, 2026, 12,
                          workdays=[date(2026, 12, 1), date(2026, 12, 2)])
    by_id = {em.employee_id: em.summary for em in stats}
    assert by_id["E001"]["absent_days"] == 0
    assert by_id["E001"]["overtime_minutes"] == 15  # 10 + 5
    assert by_id["E002"]["late_count"] == 1
    assert by_id["E002"]["absent_days"] == 1


def test_contract_missing_fields_not_filled():
    tpl = PATHS["contract_template"].read_text(encoding="utf-8")
    assert "payment_terms" in list_variables(tpl)
    result = fill_contract(tpl, {"buyer": "假客户甲"})
    assert not result.complete
    assert "{{payment_terms}}" in result.text  # 占位符保留，绝不硬填


def test_model_replace_preview_and_reject():
    plan = preview(PATHS["docs"], {"WRNK-131": "WZPK-131", "WRN-999": "WRN-230"}, erp=ERP)
    assert plan.total == 1  # 只命中 WRNK-131 一处，不误伤 WRNK-1310
    assert any("WRN-999" in r for r in plan.rejected)


def test_model_replace_apply_requires_confirmation():
    plan = preview(PATHS["docs"], {"WRNK-131": "WZPK-131"}, erp=ERP)
    try:
        apply(plan, confirmed=False)
        assert False, "未确认应拒绝执行"
    except PermissionError:
        pass


def test_model_replace_apply_with_backup_and_verify(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    f = docs / "a.txt"
    f.write_text("型号 WRNK-131，共 50 支。\n", encoding="utf-8")
    plan = preview(docs, {"WRNK-131": "WZPK-131"}, erp=ERP)
    result = apply(plan, confirmed=True)
    assert "WZPK-131" in f.read_text(encoding="utf-8")
    assert (docs / "backup" / "a.txt").exists()  # 原件已备份
    assert list(result.values())[0]["verified"] is True
