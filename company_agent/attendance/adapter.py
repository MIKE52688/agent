"""打卡机接入层。

对接方式（调研结论，按落地难度排序）：
1. 文件/CSV 导出导入 —— 今晚实现，任何考勤机都支持，先跑通。
2. 局域网 TCP 直连 —— 中控/得力等指纹人脸机多走 4370 端口厂商协议，需厂商 SDK。
3. 厂商 SDK / 云平台 API —— 钉钉/企业微信打卡走开放平台 API，需企业管理员授权。
4. 数据库只读视图 —— 老考勤软件无 API 时的兜底，只读账号 + 视图隔离。

本层只负责把原始打卡记录规范化成 Punch 对象；统计在 stats.py。
"""
import csv
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


@dataclass(frozen=True)
class Punch:
    employee_id: str
    employee_name: str
    ts: datetime
    device: str = "csv-import"
    direction: str = ""  # in / out / ""（未知）

    @property
    def dedup_key(self) -> tuple:
        return (self.employee_id, self.ts.isoformat(), self.device)


class DeviceAdapter:
    """设备适配器基类。真实设备对接时子类化 fetch() 即可，上层不用改。"""

    name = "base"

    def fetch(self) -> list[Punch]:
        raise NotImplementedError


class CsvFileAdapter(DeviceAdapter):
    """从考勤机导出的 CSV 导入。列名做宽容匹配（工号/姓名/时间/设备）。"""

    name = "csv-file"

    COLUMN_ALIASES = {
        "employee_id": ("工号", "员工编号", "employee_id", "id"),
        "employee_name": ("姓名", "员工姓名", "name"),
        "ts": ("打卡时间", "时间", "datetime", "ts"),
        "device": ("设备", "打卡机", "device"),
        "direction": ("状态", "进出", "direction"),
    }

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def fetch(self) -> list[Punch]:
        punches: list[Punch] = []
        with open(self.path, encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            field_map = self._map_fields(reader.fieldnames or [])
            for row in reader:
                ts_raw = row[field_map["ts"]].strip()
                punches.append(Punch(
                    employee_id=row[field_map["employee_id"]].strip(),
                    employee_name=row.get(field_map["employee_name"], "").strip(),
                    ts=datetime.fromisoformat(ts_raw.replace("/", "-")),
                    device=row.get(field_map.get("device", ""), "csv-import") or "csv-import",
                    direction=row.get(field_map.get("direction", ""), ""),
                ))
        return dedup(punches)

    def _map_fields(self, fieldnames: list[str]) -> dict[str, str]:
        mapping: dict[str, str] = {}
        for canonical, aliases in self.COLUMN_ALIASES.items():
            for fn in fieldnames:
                if fn.strip() in aliases:
                    mapping[canonical] = fn
                    break
        for required in ("employee_id", "ts"):
            if required not in mapping:
                raise ValueError(f"CSV 缺少必需列: {required}（现有列: {fieldnames}）")
        return mapping


class TcpDeviceAdapter(DeviceAdapter):
    """局域网 TCP 直连占位（中控类设备 4370 端口）。拿到真实设备型号后按厂商协议实现。"""

    name = "tcp-device"

    def __init__(self, host: str, port: int = 4370):
        self.host, self.port = host, port

    def fetch(self) -> list[Punch]:
        raise NotImplementedError("待拿到真实打卡机型号与厂商协议后实现")


def dedup(punches: list[Punch]) -> list[Punch]:
    seen: set[tuple] = set()
    out: list[Punch] = []
    for p in sorted(punches, key=lambda x: x.ts):
        if p.dedup_key not in seen:
            seen.add(p.dedup_key)
            out.append(p)
    return out
