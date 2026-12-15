"""NYSE/Nasdaq 常规日历。使用交易所当地日期，超出已核年份停止推算。"""
from datetime import date, datetime, timedelta


def _days(year, text):
    return {f"{year}-{x[:2]}-{x[2:]}" for x in text.split()}


CLOSED = {
    2025: _days(2025, "0101 0109 0120 0217 0418 0526 0619 0704 0901 1127 1225"),
    2026: _days(2026, "0101 0119 0216 0403 0525 0619 0703 0907 1126 1225"),
    2027: _days(2027, "0101 0118 0215 0326 0531 0618 0705 0906 1125 1224"),
    2028: _days(2028, "0117 0221 0414 0529 0619 0704 0904 1123 1225"),
}
EARLY = {"2025-07-03", "2025-11-28", "2025-12-24", "2026-11-27", "2026-12-24",
         "2027-11-26", "2028-07-03", "2028-11-24"}
# 股票开市但结算系统不办理常规交收的银行假日。周六的 2028-11-11 无额外调休。
NO_SETTLEMENT = {"2025-10-13", "2025-11-11", "2026-10-12", "2026-11-11",
                 "2027-10-11", "2027-11-11", "2028-10-09"}


def trading(day):
    dt = date.fromisoformat(day)
    if dt.year not in CLOSED or day != dt.isoformat():
        raise ValueError("美股日历未覆盖该日期，暂停生成和执行计划")
    return dt.weekday() < 5 and day not in CLOSED[dt.year]


def shift(day, step=1, *, settlement=False):
    if step not in (-1, 1):
        raise ValueError("只支持前后一个交易日")
    dt = date.fromisoformat(day)
    while True:
        dt += timedelta(days=step)
        candidate = dt.isoformat()
        if trading(candidate) and (not settlement or candidate not in NO_SETTLEMENT):
            return candidate


def opening(day):
    return datetime.fromisoformat(day + " 09:30")


def closing(day):
    return datetime.fromisoformat(day + (" 13:00" if day in EARLY else " 16:00"))


def clock(now):
    """输入无时区的纽约墙上时间。收盘后留出 20 分钟给行情源。"""
    day = now.date().isoformat()
    regular = trading(day)
    if not regular:
        phase = "休市"
    elif now < opening(day):
        phase = "盘前"
    elif now < closing(day):
        phase = "交易中"
    elif now < closing(day) + timedelta(minutes=20):
        phase = "收盘核对"
    else:
        phase = "已收盘"
    last = day if phase == "已收盘" else shift(day, -1)
    return dict(day=day, phase=phase, last=last, next=shift(last),
                close=closing(day).strftime("%H:%M") if regular else None)
