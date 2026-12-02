"""반복 계산(원본 shared/automation/recurrence.ts nextOccurrence)과 트리거 조건(triggers.ts)."""
from datetime import datetime
from zoneinfo import ZoneInfo

from app.automations.recurrence import clean_recurrence, next_occurrence, recurrence_valid
from app.automations.values import trigger_matches

SEOUL = ZoneInfo("Asia/Seoul")


def ms(y, mo, d, h=0, mi=0, tz=SEOUL) -> int:
    return int(datetime(y, mo, d, h, mi, tzinfo=tz).timestamp() * 1000)


def rec(**kw) -> dict:
    return {"frequency": "day", "interval": 1, "start": "2026-03-01", "time": "09:00", "time_zone": "Asia/Seoul",
            "end": {"type": "never"}, **kw}


def test_daily():
    r = rec()
    assert next_occurrence(r, ms(2026, 1, 1)) == ms(2026, 3, 1, 9)
    assert next_occurrence(r, ms(2026, 3, 1, 9)) == ms(2026, 3, 2, 9)
    assert next_occurrence(rec(interval=3), ms(2026, 3, 2)) == ms(2026, 3, 4, 9)


def test_hourly():
    assert next_occurrence(rec(frequency="hour", interval=2), ms(2026, 3, 1, 10, 30)) == ms(2026, 3, 1, 11)


def test_weekly_weekdays():
    # 2026-03-01은 일요일. 월·수(1, 3)
    r = rec(frequency="week", weekdays=[1, 3])
    assert next_occurrence(r, ms(2026, 3, 1, 12)) == ms(2026, 3, 2, 9)
    assert next_occurrence(r, ms(2026, 3, 2, 9)) == ms(2026, 3, 4, 9)
    assert next_occurrence(rec(frequency="week", interval=2, weekdays=[1]), ms(2026, 3, 2, 9)) == ms(2026, 3, 16, 9)


def test_monthly_last_day_and_yearly():
    r = rec(frequency="month", month_day="last", start="2026-01-31")
    assert next_occurrence(r, ms(2026, 2, 1)) == ms(2026, 2, 28, 9)
    assert next_occurrence(rec(frequency="month", month_day=31, start="2026-01-31"), ms(2026, 4, 1)) == ms(2026, 4, 30, 9)
    assert next_occurrence(rec(frequency="year", start="2024-02-29"), ms(2025, 1, 1)) == ms(2025, 2, 28, 9)


def test_end_rules():
    assert next_occurrence(rec(end={"type": "count", "count": 2}), ms(2026, 3, 5), runs=2) is None
    assert next_occurrence(rec(end={"type": "date", "date": "2026-03-02"}), ms(2026, 3, 2, 9)) is None
    assert next_occurrence(rec(end={"type": "date", "date": "2026-03-02"}), ms(2026, 3, 1, 9)) == ms(2026, 3, 2, 9)


def test_beyond_year_9999_is_none():
    """날짜 범위를 넘으면 예외 대신 None(다음 실행 없음)."""
    assert next_occurrence(rec(frequency="year", interval=1000, start="9998-01-01"), ms(9998, 6, 1)) is None
    assert next_occurrence(rec(frequency="month", interval=1000, start="9990-01-01"), ms(9990, 6, 1)) is None


def test_clean_and_valid():
    r = clean_recurrence({"frequency": "week", "interval": "2", "start": "2026-03-01", "weekdays": [1, "3", 9, 1],
                          "time": "7:30", "end": {"type": "count", "count": 0}})
    assert r == {"frequency": "week", "interval": 2, "start": "2026-03-01", "time_zone": "UTC", "weekdays": [1, 3],
                 "time": "7:30", "end": {"type": "count", "count": 1}}
    assert recurrence_valid(r)
    assert not recurrence_valid(clean_recurrence({"frequency": "day"}))  # 시작일 없음


SCHEMA = {"title": {"name": "이름", "type": "title"},
          "tags": {"name": "태그", "type": "multi_select"},
          "n": {"name": "수", "type": "number"}}
COL = {"id": "c1", "schema": SCHEMA}


def row(**props) -> dict:
    return {"id": "r1", "alive": True, "parent_table": "collection", "parent_id": "c1", "properties": props}


def test_trigger_conditions():
    added = {"type": "event", "events": [{"type": "page_added"}]}
    assert trigger_matches(added, None, row(), COL)
    assert not trigger_matches(added, row(), row(title=[["a"]]), COL)
    tag = {"type": "event", "events": [{"type": "property_edited", "property": "tags",
                                        "condition": {"op": "contains", "values": ["긴급"]}}]}
    assert trigger_matches(tag, row(), row(tags=[["긴급,기타"]]), COL)
    # 이미 들어 있던 값이면 다시 부르지 않는다(참이 될 때 한 번)
    assert not trigger_matches(tag, row(tags=[["긴급"]]), row(tags=[["긴급,기타"]]), COL)
    gt = {"type": "event", "events": [{"type": "property_edited", "property": "n",
                                       "condition": {"op": "greater_than", "values": ["10"]}}]}
    assert trigger_matches(gt, row(n=[["3"]]), row(n=[["12"]]), COL)
    assert not trigger_matches(gt, row(n=[["3"]]), row(n=[["9"]]), COL)
    both = {"type": "event", "mode": "all", "events": [*tag["events"], *gt["events"]]}
    assert not trigger_matches(both, row(), row(tags=[["긴급"]]), COL)
    # 템플릿 행은 트리거하지 않는다
    assert not trigger_matches(added, None, {**row(), "is_template": True}, COL)
