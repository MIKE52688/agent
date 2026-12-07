"""配置：路径与阈值。全部指向本地，禁止把真实数据路径指向任何云端。"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
FAKE_DIR = DATA_DIR / "fake"
OUT_DIR = DATA_DIR / "out"
AUDIT_LOG = DATA_DIR / "audit.log"

# 自研 ERP（guanjiapo-erp）的 SQLite 库。只读访问。
ERP_DB_PATH = Path.home() / "workspace" / "guanjiapo-erp" / "data" / "erp.sqlite3"

# 考勤规则默认值（寒假拿真实制度后调整）
WORK_START = "08:30"
WORK_END = "17:30"
LATE_GRACE_MINUTES = 5  # 迟到宽限

# 型号替换：置信度低于此值的候选不自动替换，进人工复核队列
REPLACE_CONFIDENCE_THRESHOLD = 0.9
