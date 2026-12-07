"""生成假数据：假 ERP 库 + 假考勤 CSV + 假合同模板 + 假文档。

全部为虚构数据（TEST-TEMP 前缀），与真实公司数据无关。
"""
import sqlite3
from pathlib import Path

FAKE_DIR = Path(__file__).resolve().parent.parent / "data" / "fake"


def build_fake_erp_db(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    conn = sqlite3.connect(path)
    conn.executescript("""
    CREATE TABLE product (id INTEGER PRIMARY KEY, code TEXT, name TEXT, spec TEXT,
        model TEXT, brand TEXT, unit_id INTEGER, is_active INTEGER);
    CREATE TABLE partner (id INTEGER PRIMARY KEY, name TEXT);
    CREATE TABLE sales_order (id INTEGER PRIMARY KEY, bill_no TEXT, bill_date TEXT,
        status TEXT, partner_id INTEGER, total_amount_cent INTEGER,
        delivery_date TEXT, order_status TEXT);
    CREATE TABLE sales_order_item (id INTEGER PRIMARY KEY, bill_id INTEGER,
        product_id INTEGER, qty REAL, unit_price_cent INTEGER, amount_cent INTEGER,
        batch_no TEXT, remark TEXT);
    """)
    conn.executemany("INSERT INTO product VALUES (?,?,?,?,?,?,?,1)", [
        (1, "TEST-TEMP-001", "铠装热电偶（假）", "K型 Ø6×300mm", "WRNK-131", "TEST", 1),
        (2, "TEST-TEMP-002", "装配式热电偶（假）", "K型 Ø16×500mm", "WRN-230", "TEST", 1),
        (3, "TEST-TEMP-003", "铂电阻（假）", "PT100 Ø6×200mm", "WZP-240", "TEST", 1),
        (4, "TEST-TEMP-004", "铠装热电阻（假）", "PT1000 Ø4×150mm", "WZPK-131", "TEST", 1),
    ])
    conn.execute("INSERT INTO partner VALUES (1, '假客户甲（虚构）')")
    conn.execute("INSERT INTO sales_order VALUES (1,'SO-FAKE-001','2026-12-01','audited',1,0,'2026-12-20','pending')")
    conn.executemany("INSERT INTO sales_order_item VALUES (?,?,?,?,?,?,?,?)", [
        (1, 1, 1, 50, 12000, 600000, "", "假订单行1"),
        (2, 1, 3, 30, 9000, 270000, "", "假订单行2"),
    ])
    conn.commit()
    conn.close()
    return path


def build_fake_attendance_csv(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["工号,姓名,打卡时间,设备"]
    # 假员工 E001 正常两天、E002 一天迟到一天缺勤（2026-12-01 周二、12-02 周三）
    lines += [
        "E001,假员工甲,2026-12-01 08:20:00,FAKE-DEV-1",
        "E001,假员工甲,2026-12-01 17:40:00,FAKE-DEV-1",
        "E001,假员工甲,2026-12-02 08:25:00,FAKE-DEV-1",
        "E001,假员工甲,2026-12-02 17:35:00,FAKE-DEV-1",
        "E002,假员工乙,2026-12-01 08:50:00,FAKE-DEV-1",
        "E002,假员工乙,2026-12-01 17:30:00,FAKE-DEV-1",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def build_fake_contract_template(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "产品购销合同（假模板）\n"
        "甲方：{{buyer}}\n乙方：{{seller}}\n"
        "产品型号：{{model}}，数量：{{qty}}，单价：{{unit_price}} 元\n"
        "交货日期：{{delivery_date}}，付款方式：{{payment_terms}}\n",
        encoding="utf-8")
    return path


def build_fake_docs(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "假加工单说明.txt").write_text(
        "产品明细：型号 WRNK-131，共 50 支。\n"
        "历史备注：客户原订单型号 WRNK-131（旧单记录，默认不动）；"
        "另有旧型号 WRN-999（目录外，应被拒绝）。\n"
        "注意：WRNK-1310 是另一个假型号，不应被误伤。\n",
        encoding="utf-8")
    return folder


def build_all() -> dict[str, Path]:
    return {
        "erp_db": build_fake_erp_db(FAKE_DIR / "fake_erp.sqlite3"),
        "attendance_csv": build_fake_attendance_csv(FAKE_DIR / "attendance.csv"),
        "contract_template": build_fake_contract_template(FAKE_DIR / "contract_template.txt"),
        "docs": build_fake_docs(FAKE_DIR / "docs"),
    }


if __name__ == "__main__":
    for k, v in build_all().items():
        print(k, "->", v)
