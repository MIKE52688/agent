"""考勤统计：按员工按月汇总出勤/迟到/早退/缺勤/加班。

规则（默认值在 config.py，寒假按公司真实制度调整）：
- 每天最早一条打卡 = 上班，最晚一条 = 下班；
- 上班晚于 WORK_START + 宽限 = 迟到；下班早于 WORK_END = 早退；
- 工作日无任何打卡 = 缺勤；下班晚于 WORK_END 的超出部分 = 加班。
"""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, time

from ..config import LATE_GRACE_MINUTES, WORK_END, WORK_START
from .adapter import Punch


@dataclass
class DayRecord:
    day: date
    first_in: time | None = None
    last_out: time | None = None
    late_minutes: int = 0
    early_minutes: int = 0
    overtime_minutes: int = 0
    absent: bool = False


@dataclass
class EmployeeMonth:
    employee_id: str
    employee_name: str
    days: list[DayRecord] = field(default_factory=list)

    @property
    def summary(self) -> dict:
        return {
            "employee_id": self.employee_id,
            "employee_name": self.employee_name,
            "workdays_present": sum(1 for d in self.days if not d.absent),
            "absent_days": sum(1 for d in self.days if d.absent),
            "late_count": sum(1 for d in self.days if d.late_minutes > 0),
            "late_minutes": sum(d.late_minutes for d in self.days),
            "early_count": sum(1 for d in self.days if d.early_minutes > 0),
            "overtime_minutes": sum(d.overtime_minutes for d in self.days),
        }


def _parse_hm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def monthly_stats(punches: list[Punch], year: int, month: int,
                  workdays: list[date] | None = None) -> list[EmployeeMonth]:
    start_t, end_t = _parse_hm(WORK_START), _parse_hm(WORK_END)
    by_emp_day: dict[tuple[str, date], list[Punch]] = defaultdict(list)
    names: dict[str, str] = {}
    for p in punches:
        if p.ts.year == year and p.ts.month == month:
            by_emp_day[(p.employee_id, p.ts.date())].append(p)
            names[p.employee_id] = p.employee_name

    if workdays is None:
        import calendar
        _, last = calendar.monthrange(year, month)
        workdays = [date(year, month, d) for d in range(1, last + 1)
                    if date(year, month, d).weekday() < 5]

    results: list[EmployeeMonth] = []
    for emp_id in sorted(names):
        em = EmployeeMonth(emp_id, names[emp_id])
        for day in workdays:
            day_punches = sorted(by_emp_day.get((emp_id, day), []), key=lambda p: p.ts)
            rec = DayRecord(day=day)
            if not day_punches:
                rec.absent = True
            else:
                rec.first_in = day_punches[0].ts.time()
                rec.last_out = day_punches[-1].ts.time()
                late = (rec.first_in.hour * 60 + rec.first_in.minute) - \
                       (start_t.hour * 60 + start_t.minute)
                rec.late_minutes = late if late > LATE_GRACE_MINUTES else 0
                early = (end_t.hour * 60 + end_t.minute) - \
                        (rec.last_out.hour * 60 + rec.last_out.minute)
                rec.early_minutes = early if early > 0 else 0
                rec.overtime_minutes = -early if early < 0 else 0
            em.days.append(rec)
        results.append(em)
    return results
