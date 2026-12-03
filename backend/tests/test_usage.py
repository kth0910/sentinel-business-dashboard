from sqlalchemy import select

import app.usage as usage
from app.usage import events_for, usage_daily
from tests.members_fixtures import add_now, as_user, call, mws  # noqa: F401
from tests.test_apply_changes import op, tx

DAY1 = 1_764_720_000_000  # 2025-12-03 09:00 KST


def test_events_for_apply_changes():
    body = {"transactions": [tx(
        op("block", "b1", [], "set", {"id": "b1", "type": "text"}),
        op("block", "b2", [], "set", {"id": "b2", "type": "text"}),
        op("block", "p1", ["properties", "title"], "set", [["x"]]),
        op("comment", "c1", [], "set", {"id": "c1"}),
    )]}
    assert events_for("applyChanges", body) == {
        "rpc:applyChanges": 1, "write:block": 1, "create:text": 2, "write:comment": 1}
    assert events_for("loadPage", {"transactions": "무시"}) == {"rpc:loadPage": 1}
    assert events_for("applyChanges", {"transactions": [None, {"operations": [1, {"pointer": "x"}]}]}) == {"rpc:applyChanges": 1}


async def test_records_and_stats(client, db, mws, monkeypatch):
    now = [DAY1]
    monkeypatch.setattr(usage, "now_ms", lambda: now[0])
    await add_now(db, mws["space"], mws["u2"], "member")
    await as_user(client, "kim@example.com")
    await call(client, "loadAccountData")
    await call(client, "loadAccountData")
    rows = (await db.execute(select(usage_daily).where(usage_daily.c.user_id == mws["u2"]))).all()
    assert {(r.day, r.event): r.count for r in rows}[("2025-12-03", "rpc:loadAccountData")] == 2

    # 멤버는 통계를 못 본다
    res = await call(client, "getUsageStats", {"spaceId": mws["space"]})
    assert res.status_code == 403, res.text

    now[0] = DAY1 + 86_400_000
    await as_user(client, "hong@example.com")
    res = await call(client, "getUsageStats", {"spaceId": mws["space"], "days": 7})
    assert res.status_code == 200, res.text
    data = res.json()
    assert [d["date"] for d in data["days"]][-2:] == ["2025-12-03", "2025-12-04"]
    assert data["days"][-2]["activeUsers"] == 2  # 홍길동(워크스페이스 만들기)·김철수
    assert data["activeUsers"] == 2 and data["members"] == 2
    load = next(e for e in data["events"] if e["event"] == "rpc:loadAccountData")
    assert load["count"] >= 2 and load["users"] >= 1
    # 멤버가 아닌 사람(이영희)의 활동은 세지 않는다
    await as_user(client, "lee@example.com")
    await call(client, "loadAccountData")
    await as_user(client, "hong@example.com")
    assert (await call(client, "getUsageStats", {"spaceId": mws["space"]})).json()["activeUsers"] == 2

    bad = await call(client, "getUsageStats", {"spaceId": mws["space"], "days": 0})
    assert bad.status_code == 400
