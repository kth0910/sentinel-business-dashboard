""""매 …마다" 반복(자동화 트리거·반복 템플릿): 원본 shared/automation/recurrence.ts의 recurrenceValid·nextOccurrence와
server api/modules/automations.ts의 cleanRecurrence.

시각은 설정한 시간대의 벽시계 기준이다(일·주·월·년은 일광 절약 시간이 바뀌어도 같은 시각). 시간 단위만 절대 간격.
"""
import calendar
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.databases.rules import DEFAULT_TIME_ZONE

FREQUENCIES = ("hour", "day", "week", "month", "year")
_YMD = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_TIME = re.compile(r"^(\d{1,2}):(\d{2})$")
_LIMIT = 5000
_HOUR = 3_600_000
_DAY = 86_400_000


def _zone(name: Any) -> ZoneInfo:
    if isinstance(name, str) and name:
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            pass
    return ZoneInfo(DEFAULT_TIME_ZONE)


def _ymd(s: Any) -> date | None:
    m = _YMD.match(s) if isinstance(s, str) else None
    if not m:
        return None
    try:
        return date(int(m[1]), int(m[2]), int(m[3]))
    except ValueError:
        return None


def _hm(t: Any) -> tuple[int, int]:
    m = _TIME.match(t) if isinstance(t, str) else None
    # "자정 무렵"(시각 없음): 00:00에 돈다
    return (min(23, int(m[1])), min(59, int(m[2]))) if m else (0, 0)


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def clean_recurrence(r: Any) -> dict | None:
    """원본 cleanRecurrence: 화면이 보낸 값에서 알려진 모양만 남긴다."""
    if not isinstance(r, dict):
        return None
    try:
        interval = int(float(r.get("interval") or 1))
    except (TypeError, ValueError):
        interval = 1
    start = r.get("start")
    tz = r.get("time_zone")
    out: dict[str, Any] = {
        "frequency": r.get("frequency") if r.get("frequency") in FREQUENCIES else "day",
        "interval": max(1, min(1000, interval)),
        "start": start if isinstance(start, str) and _YMD.match(start) else "",
        "time_zone": tz[:64] if isinstance(tz, str) and tz else "UTC",
    }
    if isinstance(r.get("weekdays"), list):
        days: list[int] = []
        for d in r["weekdays"]:
            try:
                n = float(d)
            except (TypeError, ValueError):
                continue
            if n.is_integer() and 0 <= n <= 6 and int(n) not in days:
                days.append(int(n))
        out["weekdays"] = days
    md = r.get("month_day")
    if md == "last" or (_is_int(md) and 1 <= md <= 31):
        out["month_day"] = md
    if _is_int(r.get("month")) and 1 <= r["month"] <= 12:
        out["month"] = r["month"]
    if isinstance(r.get("time"), str) and _TIME.match(r["time"]):
        out["time"] = r["time"]
    end = r.get("end") if isinstance(r.get("end"), dict) else {}
    if end.get("type") == "count":
        try:
            count = int(float(end.get("count") or 1))
        except (TypeError, ValueError):
            count = 1
        out["end"] = {"type": "count", "count": max(1, min(100_000, count))}
    elif end.get("type") == "date" and isinstance(end.get("date"), str) and _YMD.match(end["date"]):
        out["end"] = {"type": "date", "date": end["date"]}
    else:
        out["end"] = {"type": "never"}
    return out


def recurrence_valid(r: Any) -> bool:
    if not isinstance(r, dict):
        return False
    if r.get("frequency") not in FREQUENCIES:
        return False
    iv = r.get("interval")
    if not _is_int(iv) or iv < 1 or iv > 1000:
        return False
    if not _ymd(r.get("start")):
        return False
    wds = r.get("weekdays")
    if r["frequency"] == "week" and wds and any(not _is_int(d) or d < 0 or d > 6 for d in wds):
        return False
    if r.get("time") and not (isinstance(r["time"], str) and _TIME.match(r["time"])):
        return False
    end = r.get("end") if isinstance(r.get("end"), dict) else {}
    if end.get("type") == "count" and (not _is_int(end.get("count")) or end["count"] < 1):
        return False
    if end.get("type") == "date" and not _ymd(end.get("date")):
        return False
    return True


def _days_in(y: int, m: int) -> int:
    return calendar.monthrange(y, m)[1]


_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _local(ms: int, zone: ZoneInfo) -> datetime:
    # datetime.fromtimestamp는 Windows에서 먼 미래(3000년 뒤)에 OSError를 낸다
    return (_EPOCH + timedelta(milliseconds=ms)).astimezone(zone)


def next_occurrence(r: dict, after: int, runs: int = 0) -> int | None:
    """`after`(epoch ms) 뒤의 첫 실행 시각. 끝났으면 None(횟수 끝은 `runs`로 본다). 9999년을 넘는 날짜도 None."""
    try:
        return _next_occurrence(r, after, runs)
    except (ValueError, OverflowError, OSError):
        return None


def _next_occurrence(r: dict, after: int, runs: int) -> int | None:
    if not recurrence_valid(r):
        return None
    end = r.get("end") if isinstance(r.get("end"), dict) else {}
    if end.get("type") == "count" and runs >= end["count"]:
        return None
    zone = _zone(r.get("time_zone"))
    start = _ymd(r["start"])
    assert start is not None
    hour, minute = _hm(r.get("time"))
    end_date = _ymd(end.get("date")) if end.get("type") == "date" else None

    def at(d: date, h: int = hour, mi: int = minute) -> int:
        return int(datetime(d.year, d.month, d.day, h, mi, tzinfo=zone).timestamp() * 1000)

    end_ms = int(datetime(end_date.year, end_date.month, end_date.day, 23, 59, 59, 999000, tzinfo=zone).timestamp() * 1000) \
        if end_date else None

    def past_end(ts: int) -> bool:
        return end_ms is not None and ts > end_ms

    start_at = at(start)
    n = max(1, r["interval"])
    freq = r["frequency"]
    if freq == "hour":
        step = n * _HOUR
        k = 0 if after < start_at else (after - start_at) // step + 1
        ts = start_at + k * step
        return None if past_end(ts) else ts
    if freq == "day":
        k = max(0, (after - start_at) // (n * _DAY) - 1) if after > start_at else 0
        for _ in range(_LIMIT):
            ts = at(start + timedelta(days=k * n))
            if past_end(ts):
                return None
            if ts > after and ts >= start_at:
                return ts
            k += 1
        return None
    if freq == "week":
        start_dow = (start.weekday() + 1) % 7  # 0=일요일
        days = sorted(r.get("weekdays") or [start_dow])
        week0 = start - timedelta(days=start_dow)
        week0_ms = at(week0)
        w = max(0, (after - week0_ms) // (7 * _DAY * n) - 1) if after > week0_ms else 0
        for _ in range(_LIMIT):
            ws = week0 + timedelta(days=w * 7 * n)
            if past_end(at(ws)):
                return None
            for d in days:
                ts = at(ws + timedelta(days=d))
                if ts < start_at:
                    continue
                if past_end(ts):
                    return None
                if ts > after:
                    return ts
            w += 1
        return None
    if freq == "month":
        md = r.get("month_day")

        def day_of(y: int, m: int) -> int:
            return _days_in(y, m) if md == "last" else min(md if _is_int(md) else start.day, _days_in(y, m))

        k = 0
        if after > start_at:
            a = _local(after, zone)
            months = (a.year - start.year) * 12 + (a.month - start.month)
            k = max(0, months // n - 1)
        for _ in range(_LIMIT):
            total = start.month - 1 + k * n
            y, m = start.year + total // 12, total % 12 + 1
            ts = at(date(y, m, day_of(y, m)))
            if past_end(ts):
                return None
            if ts >= start_at and ts > after:
                return ts
            k += 1
        return None
    if freq == "year":
        month = r.get("month") if _is_int(r.get("month")) else start.month
        md = r.get("month_day")
        k = 0
        if after > start_at:
            k = max(0, (_local(after, zone).year - start.year) // n - 1)
        for _ in range(_LIMIT):
            y = start.year + k * n
            d = _days_in(y, month) if md == "last" else min(md if _is_int(md) else start.day, _days_in(y, month))
            ts = at(date(y, month, d))
            if past_end(ts):
                return None
            if ts >= start_at and ts > after:
                return ts
            k += 1
        return None
    return None
