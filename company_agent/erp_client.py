"""ERP 集成接口：只读访问自研 ERP（guanjiapo-erp）的 SQLite 库。

调研结论落地：
- 只读先行：本模块所有连接都用 mode=ro 打开，物理上写不进去；
- 不直连业务表拼 SQL 给模型——这里是代码层封装好的确定性查询；
- 写操作不走这里，一律生成草稿单据文件，人工在 ERP 内确认过账。
"""
import sqlite3
from pathlib import Path

from .config import ERP_DB_PATH


class ErpClient:
    def __init__(self, db_path: str | Path = ERP_DB_PATH):
        self.db_path = Path(db_path)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        return conn

    def product_catalog(self) -> list[dict]:
        """产品目录：型号替换与加工单生成的唯一事实来源。"""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, code, name, spec, model, brand, unit_id, is_active "
                "FROM product WHERE is_active = 1"
            ).fetchall()
        return [dict(r) for r in rows]

    def sales_orders(self, status: str | None = None) -> list[dict]:
        sql = ("SELECT o.id, o.bill_no, o.bill_date, o.status, o.partner_id, "
               "o.total_amount_cent, o.delivery_date, o.order_status "
               "FROM sales_order o")
        params: tuple = ()
        if status:
            sql += " WHERE o.status = ?"
            params = (status,)
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def sales_order_items(self, order_id: int) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT i.product_id, i.qty, i.unit_price_cent, i.amount_cent, "
                "i.batch_no, i.remark, p.code AS product_code, p.name AS product_name, "
                "p.model AS product_model, p.spec AS product_spec "
                "FROM sales_order_item i JOIN product p ON p.id = i.product_id "
                "WHERE i.bill_id = ?",
                (order_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def partner_name(self, partner_id: int | None) -> str:
        if partner_id is None:
            return ""
        with self._connect() as conn:
            row = conn.execute("SELECT name FROM partner WHERE id = ?",
                               (partner_id,)).fetchone()
        return row["name"] if row else ""
