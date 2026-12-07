"""评审意见改进测试（2026-12-06）：订单版本绑定、型号替换位置/哈希/范围、隐私分级。

全部假数据；改单/撤单通过直接改 tmp 下的假 ERP 库模拟（ErpClient 仍只读）。
"""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from company_agent import audit as audit_mod
from company_agent import fake_data, privacy
from company_agent.erp_client import ErpClient
from company_agent.model_replace import StalePlanError, apply, preview
from company_agent.orders import (StaleDraftError, ValidationError,
                                  confirm_work_order, make_work_order)


def _erp(tmp_path) -> tuple[ErpClient, Path]:
    db = fake_data.build_fake_erp_db(tmp_path / "fake_erp.sqlite3")
    return ErpClient(db), db


def _mutate(db: Path, sql: str, params: tuple = ()) -> None:
    conn = sqlite3.connect(db)
    conn.execute(sql, params)
    conn.commit()
    conn.close()


# ---------- (1) 加工单草稿绑定订单版本 ----------

def test_draft_binds_order_version(tmp_path):
    erp, _ = _erp(tmp_path)
    wo = make_work_order("SO-FAKE-001", erp=erp)
    assert wo.order_version  # 草稿必须带订单版本指纹
    assert wo.to_dict()["order_version"] == wo.order_version


def test_duplicate_generation_idempotent(tmp_path):
    erp, _ = _erp(tmp_path)
    a = make_work_order("SO-FAKE-001", erp=erp)
    b = make_work_order("SO-FAKE-001", erp=erp)
    assert a.work_order_no == b.work_order_no
    assert a.order_version == b.order_version
    assert a.to_dict() == b.to_dict()  # 重复生成 = 同一份草稿


def test_confirm_unchanged_order(tmp_path):
    erp, _ = _erp(tmp_path)
    wo = make_work_order("SO-FAKE-001", erp=erp)
    confirm_work_order(wo, erp=erp)
    assert wo.status == "confirmed"
    confirm_work_order(wo, erp=erp)  # 重复确认幂等
    assert wo.status == "confirmed"


def test_order_changed_invalidates_draft(tmp_path):
    erp, db = _erp(tmp_path)
    wo = make_work_order("SO-FAKE-001", erp=erp)
    _mutate(db, "UPDATE sales_order_item SET qty = 80 WHERE id = 1")  # 改单：50 -> 80
    try:
        confirm_work_order(wo, erp=erp)
        assert False, "订单已变更，确认应被拒绝"
    except StaleDraftError as e:
        assert "变更" in str(e)
    assert wo.status == "invalidated"
    assert wo.invalid_reason
    # 重新生成 → 新版本 → 可确认
    wo2 = make_work_order("SO-FAKE-001", erp=erp)
    assert wo2.order_version != wo.order_version
    assert wo2.lines[0].qty == 80
    confirm_work_order(wo2, erp=erp)
    assert wo2.status == "confirmed"


def test_order_cancelled_invalidates_draft(tmp_path):
    erp, db = _erp(tmp_path)
    wo = make_work_order("SO-FAKE-001", erp=erp)
    _mutate(db, "UPDATE sales_order SET status = 'cancelled' WHERE bill_no = 'SO-FAKE-001'")
    try:
        confirm_work_order(wo, erp=erp)
        assert False, "订单已撤销，确认应被拒绝"
    except StaleDraftError as e:
        assert "撤销" in str(e)
    assert wo.status == "invalidated"
    # 撤单后也不能再生成新草稿
    try:
        make_work_order("SO-FAKE-001", erp=erp)
        assert False, "已撤销订单不应生成加工单"
    except ValidationError:
        pass


def test_order_deleted_invalidates_draft(tmp_path):
    erp, db = _erp(tmp_path)
    wo = make_work_order("SO-FAKE-001", erp=erp)
    _mutate(db, "DELETE FROM sales_order WHERE bill_no = 'SO-FAKE-001'")
    try:
        confirm_work_order(wo, erp=erp)
        assert False, "订单已不存在，确认应被拒绝"
    except StaleDraftError:
        pass
    assert wo.status == "invalidated"


def test_missing_delivery_date_rejected(tmp_path):
    erp, db = _erp(tmp_path)
    _mutate(db, "INSERT INTO sales_order VALUES (2,'SO-FAKE-002','2026-12-02','audited',1,0,NULL,'pending')")
    _mutate(db, "INSERT INTO sales_order_item VALUES (3,2,1,10,12000,120000,'','假行')")
    try:
        make_work_order("SO-FAKE-002", erp=erp)
        assert False, "缺交期应拒绝生成"
    except ValidationError as e:
        assert "缺字段" in str(e) and "交期" in str(e)


# ---------- (2) 型号替换：位置/预期次数/文件哈希/范围规则 ----------

def _docs(tmp_path) -> Path:
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "a.txt").write_text(
        "产品明细：型号 WRNK-131，共 50 支。\n"
        "第二行也有 WRNK-131 一处。\n"
        "历史备注：客户原订单型号 WRNK-131，旧单记录。\n",
        encoding="utf-8")
    return docs


def test_preview_lists_positions_and_expected_count(tmp_path):
    erp, _ = _erp(tmp_path)
    docs = _docs(tmp_path)
    plan = preview(docs, {"WRNK-131": "WZPK-131"}, erp=erp)
    assert plan.total == 2  # 产品明细 2 处；备注 1 处默认跳过
    hit = plan.hits[0]
    assert hit.expected_count == 2
    assert [p.line_no for p in hit.positions] == [1, 2]
    assert all(p.offset >= 0 and p.context for p in hit.positions)
    assert hit.file_hash  # 预览绑定文件哈希
    assert len(plan.skipped) == 1
    assert plan.skipped[0].scope == "remark"
    assert plan.skipped[0].count == 1


def test_preview_include_remarks_opt_in(tmp_path):
    erp, _ = _erp(tmp_path)
    docs = _docs(tmp_path)
    plan = preview(docs, {"WRNK-131": "WZPK-131"}, erp=erp, include_remarks=True)
    assert plan.total == 3
    assert plan.skipped == []


def test_apply_rejects_when_file_changed_after_preview(tmp_path):
    erp, _ = _erp(tmp_path)
    docs = _docs(tmp_path)
    plan = preview(docs, {"WRNK-131": "WZPK-131"}, erp=erp)
    f = docs / "a.txt"
    f.write_text(f.read_text(encoding="utf-8") + "确认后被人改了一行。\n",
                 encoding="utf-8")  # 确认后原文件被改
    try:
        apply(plan, confirmed=True)
        assert False, "文件哈希不一致应拒绝执行"
    except StalePlanError:
        pass
    # 一个字都没被替换
    assert "WRNK-131" in f.read_text(encoding="utf-8")
    assert "WZPK-131" not in f.read_text(encoding="utf-8")
    assert not (docs / "backup").exists() or not list((docs / "backup").iterdir())


def test_apply_only_replaces_product_detail_scope(tmp_path):
    erp, _ = _erp(tmp_path)
    docs = _docs(tmp_path)
    plan = preview(docs, {"WRNK-131": "WZPK-131"}, erp=erp)
    result = apply(plan, confirmed=True)
    text = (docs / "a.txt").read_text(encoding="utf-8")
    lines = text.splitlines()
    assert "WZPK-131" in lines[0] and "WZPK-131" in lines[1]
    assert "WRNK-131" in lines[2]  # 历史备注行原样保留
    info = list(result.values())[0]
    assert info["actual"] == info["expected"] == {"WRNK-131": 2}
    assert info["verified"] is True
    assert (docs / "backup" / "a.txt").exists()


# ---------- (3) 隐私字段分级 + 审计日志脱敏 ----------

def test_privacy_classification():
    assert privacy.classify_field("product_model") == privacy.MODEL_OK
    assert privacy.classify_field("qty") == privacy.MODEL_OK
    assert privacy.classify_field("employee_id") == privacy.MODEL_OK
    assert privacy.classify_field("employee_name") == privacy.MASKED
    assert privacy.classify_field("customer") == privacy.MASKED
    assert privacy.classify_field("contract_text") == privacy.LOCAL_ONLY
    assert privacy.classify_field("ts") == privacy.LOCAL_ONLY
    assert privacy.classify_field("unit_price_cent") == privacy.LOCAL_ONLY
    assert privacy.classify_field("whatever_unknown") == privacy.LOCAL_ONLY  # 默认严格


def test_filter_for_model_and_assert():
    payload = {
        "order_no": "SO-FAKE-001",
        "customer": "假客户甲",
        "total_amount_cent": 870000,
        "lines": [{"product_model": "WRNK-131", "qty": 50,
                   "unit_price_cent": 12000, "remark": "内部备注"}],
        "contract_text": "合同全文……",
    }
    safe = privacy.filter_for_model(payload)
    assert safe["order_no"] == "SO-FAKE-001"
    assert safe["customer"].startswith("客户#") and "假客户甲" not in safe["customer"]
    assert "total_amount_cent" not in safe
    assert "contract_text" not in safe
    assert safe["lines"][0] == {"product_model": "WRNK-131", "qty": 50}
    privacy.assert_model_safe(safe)  # 过滤后安全
    try:
        privacy.assert_model_safe(payload)
        assert False, "含只留本机字段应报错"
    except ValueError as e:
        assert "total_amount_cent" in str(e)


def test_audit_log_redacts_contract_text_and_attendance_detail(tmp_path, monkeypatch):
    log_path = tmp_path / "audit.log"
    monkeypatch.setattr(audit_mod, "AUDIT_LOG", log_path)
    secret_contract = "合同全文内容" * 100  # 长文本
    punches = [{"employee_id": f"E{i:03d}", "ts": "2026-12-01 08:20:00"}
               for i in range(20)]  # 考勤明细
    audit_mod.log_call("contracts.make_contract", "tester",
                       {"contract_text": secret_contract, "punches": punches,
                        "employee_name": "假员工甲", "order_no": "SO-FAKE-001"},
                       "合同草稿生成")
    content = log_path.read_text(encoding="utf-8")
    assert secret_contract not in content      # 合同全文不落盘
    assert "2026-12-01 08:20:00" not in content  # 考勤明细不落盘
    assert "假员工甲" not in content            # 姓名脱敏
    assert "sha256" in content                  # 只记哈希/摘要
    assert "SO-FAKE-001" in content             # 业务标识保留，审计可用
