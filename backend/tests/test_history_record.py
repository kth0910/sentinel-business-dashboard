"""저장 경로에서 페이지 기록(버전·활동) 쌓기."""
from app.history.serialize import MAX_SNAPSHOT_BLOCKS
from app.records.seed import save
from app.records.store import get_record, new_id
from tests.db_fixtures import create_database, set_fields, text
from tests.history_fixtures import (  # noqa: F401  (픽스처)
    MIN,
    activities,
    add_page,
    add_text,
    clock,
    hws,
    set_title,
    snapshots,
    titles,
)
from tests.members_fixtures import as_user, mws  # noqa: F401
from tests.share_fixtures import perm
from tests.test_apply_changes import apply, op, tx


async def test_edit_records_activity(client, db, hws, clock):
    sp, p, t = hws["space"], hws["P"], hws["T"]
    await set_title(client, sp, t, "둘째")
    acts = await activities(db, p)
    assert [(a.user_id, a.type) for a in acts] == [(hws["u1"], "edited")]
    assert acts[0].data["blocks"] == [t]
    clock.tick(2 * MIN)
    t2 = await add_text(client, sp, p, "새 문단")
    acts = await activities(db, p)
    assert len(acts) == 1
    assert acts[0].last_time == clock.t
    assert set(acts[0].data["blocks"]) >= {t, t2}
    clock.tick(6 * MIN)
    await set_title(client, sp, t, "셋째")
    assert len(await activities(db, p)) == 2
    # 새 하위 페이지 만들기는 그 페이지의 "created"
    c = await add_page(client, sp, p, "하위")
    assert [a.type for a in await activities(db, c)] == ["created"]


async def test_first_edit_takes_base_snapshot(client, db, hws, clock):
    sp, p, t = hws["space"], hws["P"], hws["T"]
    await set_title(client, sp, t, "바뀐 줄")
    snaps = await snapshots(db, p)
    assert len(snaps) == 1
    assert titles(snaps[0])[t] == "첫 줄"  # 편집 전 상태
    assert titles(snaps[0])[p] == "보고서"
    assert snaps[0].created_time < clock.t


async def test_snapshot_after_pause(client, db, hws, clock):
    sp, p, t = hws["space"], hws["P"], hws["T"]
    await set_title(client, sp, t, "하나")  # 기준 버전("첫 줄")
    clock.tick(30_000)
    await set_title(client, sp, t, "둘")
    assert len(await snapshots(db, p)) == 1  # 같은 편집 묶음
    second = clock.t
    clock.tick(2 * MIN)
    await set_title(client, sp, t, "셋")
    snaps = await snapshots(db, p)
    assert len(snaps) == 2
    assert snaps[1].created_time == second
    assert titles(snaps[1])[t] == "둘"
    assert snaps[1].author_ids == [hws["u1"]]
    # 다른 사람의 편집 묶음은 그 사람이 작성자
    await set_fields(db, "block", p, permissions=[perm(hws["u1"], "editor"), perm(hws["u2"], "read_and_write")])
    await as_user(client, "kim@example.com")
    clock.tick(2 * MIN)
    await set_title(client, sp, t, "김철수")
    clock.tick(2 * MIN)
    await as_user(client, "hong@example.com")
    await set_title(client, sp, t, "홍길동")
    snaps = await snapshots(db, p)
    assert titles(snaps[-1])[t] == "김철수"
    assert snaps[-1].author_ids == [hws["u2"]]


async def test_snapshot_every_10_minutes_while_editing(client, db, hws, clock):
    sp, p, t = hws["space"], hws["P"], hws["T"]
    await set_title(client, sp, t, "0")
    n0 = len(await snapshots(db, p))
    for i in range(1, 23):  # 30초 간격 11분
        clock.tick(30_000)
        await set_title(client, sp, t, str(i))
    snaps = await snapshots(db, p)
    assert len(snaps) == n0 + 1
    assert titles(snaps[-1])[t] == "19"  # 10분 지난 첫 쓰기 직전 상태


async def test_unchanged_content_not_snapshotted(client, db, hws, clock):
    sp, p, t = hws["space"], hws["P"], hws["T"]
    await set_title(client, sp, t, "임시")
    clock.tick(10_000)
    await set_title(client, sp, t, "첫 줄")  # 되돌림: 기준 버전과 같은 내용
    clock.tick(2 * MIN)
    await set_title(client, sp, t, "다음")
    assert len(await snapshots(db, p)) == 1


async def test_row_edit_counts_for_database_page(client, db, hws, clock):
    sp, p = hws["space"], hws["P"]
    d = await create_database(client, sp, p, rows=[{"title": "행 1"}])
    row = d["rows"][0]
    clock.tick(10 * MIN)
    await set_title(client, sp, row, "행 하나")
    assert row in (await activities(db, p))[-1].data["blocks"]
    assert [a.type for a in await activities(db, row)] == ["created", "edited"]  # 행 페이지 자신의 기록
    # 데이터베이스가 있는 페이지의 버전에는 행 값이 담긴다
    snap = (await snapshots(db, p))[-1]
    rows = snap.data["databases"][d["block"]]["rows"]
    assert [r["id"] for r in rows] == [row]
    assert "content" not in rows[0]


async def test_permission_change_recorded(client, db, hws, clock):
    sp, p = hws["space"], hws["P"]
    page = await get_record(db, "block", p)
    res = await apply(client, tx(op("block", p, ["permissions"], "set", [*page["permissions"], perm(hws["u2"], "reader")], space_id=sp)))
    assert res.status_code == 200, res.text
    acts = await activities(db, p)
    assert [a.type for a in acts] == ["permissions"]
    assert acts[0].data["changes"] == [{"type": "user_permission", "userId": hws["u2"], "before": "none", "after": "reader"}]
    # 5분 안에 같은 사람을 다시 바꾸면 처음 이전 역할과 마지막 새 역할로 합친다
    page = await get_record(db, "block", p)
    perms = [x if x.get("user_id") != hws["u2"] else {**x, "role": "read_and_write"} for x in page["permissions"]]
    await apply(client, tx(op("block", p, ["permissions"], "set", perms, space_id=sp)))
    acts = await activities(db, p)
    assert len(acts) == 1
    assert acts[0].data["changes"][0]["before"] == "none"
    assert acts[0].data["changes"][0]["after"] == "read_and_write"
    # 하위 페이지의 상속 끊기
    c = await add_page(client, sp, p, "하위")
    clock.tick(MIN)
    res = await apply(client, tx(op("block", c, [], "update", {"permissions_unlinked": True, "permissions": [perm(hws["u1"], "editor")]}, space_id=sp)))
    assert res.status_code == 200, res.text
    acts = [a for a in await activities(db, c) if a.type == "permissions"]
    assert acts[0].data["unlinked"] is True


async def test_rejected_call_records_nothing(client, db, hws, clock):
    sp, p, t = hws["space"], hws["P"], hws["T"]
    await as_user(client, "lee@example.com")  # u3: P를 공유받지 않음
    res = await apply(client, tx(op("block", t, ["properties", "title"], "set", text("몰래"), space_id=sp)))
    assert res.status_code == 403
    assert await activities(db, p) == []
    assert await snapshots(db, p) == []


async def test_snapshot_caps(client, db, hws, clock, monkeypatch):
    from app.history import serialize

    sp, p, t = hws["space"], hws["P"], hws["T"]
    monkeypatch.setattr(serialize, "MAX_SNAPSHOT_BLOCKS", 3)
    # 블록이 상한을 넘는 페이지는 버전을 남기지 않고, 활동은 남긴다
    page = await get_record(db, "block", p)
    ids = []
    for i in range(3):
        bid = new_id()
        await save(db, "block", {"id": bid, "type": "text", "properties": {"title": text(f"{i}")}, "parent_id": p,
                                  "parent_table": "block", "alive": True, "space_id": sp})
        ids.append(bid)
    await save(db, "block", {**page, "content": [*page["content"], *ids]})
    await db.commit()
    await set_title(client, sp, t, "바뀜")
    assert await snapshots(db, p) == []
    assert len(await activities(db, p)) == 1
    assert MAX_SNAPSHOT_BLOCKS == 5000
    # 버전을 남기지 못한 페이지는 쓰기마다 다시 읽지 않는다(10분에 한 번)
    from app.history import record

    calls = []
    real = record.serialize_page

    async def counting(*a, **kw):
        calls.append(1)
        return await real(*a, **kw)

    monkeypatch.setattr(record, "serialize_page", counting)
    for i in range(3):
        clock.tick(2 * MIN)
        await set_title(client, sp, t, f"다시 {i}")
    assert calls == []
    clock.tick(10 * MIN)
    await set_title(client, sp, t, "10분 뒤")
    assert len(calls) == 1
