"""A股交易日历。日期按北京时间计算，最后完整交易日以 15:05 为界。"""
from datetime import date, datetime, timedelta, timezone
from typing import Optional, Union


BEIJING = timezone(timedelta(hours=8), name="Asia/Shanghai")
SESSION_CLOSE = "15:05"

# 上交所、深交所公布的休市日。只列工作日，周末本来就不开市。
MARKET_HOLIDAYS = {
    "2026-01-01", "2026-01-02",
    "2026-02-16", "2026-02-17", "2026-02-18", "2026-02-19", "2026-02-20", "2026-02-23",
    "2026-04-06",
    "2026-05-01", "2026-05-04", "2026-05-05",
    "2026-06-19",
    "2026-09-25",
    "2026-10-01", "2026-10-02", "2026-10-05", "2026-10-06", "2026-10-07",
}


def beijing_now(now: Optional[datetime] = None) -> datetime:
    """返回带北京时区的当前时间。无时区的输入按北京时间理解。"""
    if now is None:
        return datetime.now(BEIJING)
    if now.tzinfo is None:
        return now.replace(tzinfo=BEIJING)
    return now.astimezone(BEIJING)


def beijing_stamp(now: Optional[datetime] = None) -> str:
    return beijing_now(now).isoformat(timespec="seconds")


def is_market_closed(day: Union[date, datetime, str]) -> bool:
    current = _as_date(day)
    return current.weekday() >= 5 or current.isoformat() in MARKET_HOLIDAYS


def is_trading_day(day: Union[date, datetime, str]) -> bool:
    return not is_market_closed(day)


def next_trading_day(day: Union[date, datetime, str]) -> str:
    """下一个交易日。周末和交易所休市日都跳过。"""
    current = _as_date(day) + timedelta(days=1)
    while is_market_closed(current):
        current += timedelta(days=1)
    return current.isoformat()


def previous_trading_day(day: Union[date, datetime, str]) -> str:
    current = _as_date(day) - timedelta(days=1)
    while is_market_closed(current):
        current -= timedelta(days=1)
    return current.isoformat()


def last_complete_session(now: Optional[datetime] = None) -> str:
    """最近一个已收盘的交易日。15:05 前不含当天，周末和休市日往前跳。"""
    current = beijing_now(now)
    day = current.date()
    if current.strftime("%H:%M") < SESSION_CLOSE:
        day = day - timedelta(days=1)
    while is_market_closed(day):
        day = day - timedelta(days=1)
    return day.isoformat()


def trading_day_offset(day: Union[date, datetime, str], steps: int) -> str:
    """从某日向前或向后移动若干个交易日。steps 为 0 时返回当天或之前最近交易日。"""
    current = _as_date(day)
    if steps == 0:
        while is_market_closed(current):
            current -= timedelta(days=1)
        return current.isoformat()
    step = 1 if steps > 0 else -1
    left = abs(int(steps))
    while left:
        current += timedelta(days=step)
        if is_trading_day(current):
            left -= 1
    return current.isoformat()


def horizon_window(signal_date: str, horizon: int) -> tuple:
    """T 日信号的观察起点是 T+1，终点是从 T+1 起第 horizon 个交易日。"""
    if horizon < 1:
        raise ValueError("观察期限至少为 1 个交易日")
    start = next_trading_day(signal_date)
    end = trading_day_offset(start, horizon - 1)
    return start, end


def trading_days_between(start: str, end: str) -> list:
    """闭区间内的交易日，含起止日。"""
    current = _as_date(start)
    last = _as_date(end)
    days = []
    while current <= last:
        if is_trading_day(current):
            days.append(current.isoformat())
        current += timedelta(days=1)
    return days


def _as_date(day: Union[date, datetime, str]) -> date:
    if isinstance(day, datetime):
        return beijing_now(day).date()
    if isinstance(day, date):
        return day
    return datetime.strptime(str(day)[:10], "%Y-%m-%d").date()
