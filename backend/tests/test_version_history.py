"""버전 기록 보기·이름 붙이기·미리보기(권한을 지키는지)."""
from app.history import record
from app.records.permissions import Lookup
from app.records.store import get_record
from tests.db_fixtures import add_permissions, create_database, set_fields, text
from tests.history_fixtures import (  # noqa: F401  (픽스처)
    MIN,
    add_page,
    add_text,
    clock,
    hws,
    set_title,
    snapshots,
    titles,
)
from tests.members_fixtures import as_user, call, mws  # noqa: F401
from tests.share_fixtures import perm


async def _history(client, page_id):
    res = await call(client, "getVersionHistory", {"pageId": page_id})
    assert res.status_code == 200, res.text
    return res.json()


async def _snap_now(db, page_id, at, authors):
    """지금 상태를 버전으로(준비용)."""
    assert await record.take_snapshot(db, Lookup(db), page_id, authors, at)
    await db.commit()


async def test_history_lists_versions(client, db, hws, clock):
    sp, p, t = hws["space"], hws["P"], hws["T"]
    await set_title(client, sp, t, "하나")  # 기준 버전("첫 줄")
    clock.tick(2 * MIN)
    await set_title(client, sp, t, "둘")  # 쉰 뒤라 "하나"를 버전으로
    clock.tick(MIN)
    body = await _history(client, p)
    vs = body["versions"]
    # 마지막 버전 뒤의 편집("둘")도 버전 하나로 접혀 맨 위가 지금 페이지다
    assert len(vs) == 3
    assert [v["current"] for v in vs] == [True, False, False]
    assert vs[0]["createdTime"] > vs[1]["createdTime"] > vs[2]["createdTime"]
    assert vs[0]["authorIds"] == [hws["u1"]]
    assert hws["u1"] in body["recordMap"]["lit_user"]
    assert body["bookmarks"] == {}
    snaps = await snapshots(db, p)
    assert [titles(s)[t] for s in snaps] == ["첫 줄", "하나", "둘"]
    # 다시 열어도 같은 내용은 버전을 더 만들지 않는다
    assert len((await _history(client, p))["versions"]) == 3


async def test_history_first_open_takes_version(client, db, hws, clock):
    body = await _history(client, hws["P"])
    assert len(body["versions"]) == 1
    assert body["versions"][0]["current"] is True


async def test_history_needs_edit_access(client, db, hws, clock):
    p = hws["P"]
    await add_permissions(db, p, perm(hws["u2"], "reader"))
    await as_user(client, "kim@example.com")
    res = await call(client, "getVersionHistory", {"pageId": p})
    assert res.status_code == 403
    assert res.json()["message"] == "버전 기록은 편집 권한이 있는 사람만 볼 수 있습니다."
    await as_user(client, "lee@example.com")
    assert (await call(client, "getVersionHistory", {"pageId": p})).status_code == 404
    assert (await call(client, "getVersionHistory", {"pageId": 3})).status_code == 404
    snap = (await snapshots(db, p))
    assert snap == []  # 거절된 사람은 버전을 만들지 않는다


async def test_bookmark_version(client, db, hws, clock):
    p = hws["P"]
    v = (await _history(client, p))["versions"][0]
    res = await call(client, "bookmarkVersion", {"snapshotId": v["id"], "name": "초안"})
    assert res.status_code == 200, res.text
    assert (await _history(client, p))["bookmarks"] == {v["id"]: "초안"}
    await call(client, "bookmarkVersion", {"snapshotId": v["id"], "name": "초안 2"})
    assert (await _history(client, p))["bookmarks"] == {v["id"]: "초안 2"}
    # 이름은 붙인 사람에게만
    await add_permissions(db, p, perm(hws["u2"], "read_and_write"))
    await as_user(client, "kim@example.com")
    assert (await _history(client, p))["bookmarks"] == {}
    # 읽기만 하는 사람·없는 버전은 이름을 붙일 수 없다
    await as_user(client, "lee@example.com")
    assert (await call(client, "bookmarkVersion", {"snapshotId": v["id"], "name": "x"})).status_code == 404
    assert (await call(client, "bookmarkVersion", {"snapshotId": "없음", "name": "x"})).status_code == 404
    await as_user(client, "hong@example.com")
    assert (await call(client, "bookmarkVersion", {"snapshotId": v["id"], "name": 3})).status_code == 400
    await call(client, "bookmarkVersion", {"snapshotId": v["id"], "name": None})
    assert (await _history(client, p))["bookmarks"] == {}


async def test_preview_and_changed_blocks(client, db, hws, clock):
    sp, p, t = hws["space"], hws["P"], hws["T"]
    await set_title(client, sp, t, "하나")
    clock.tick(2 * MIN)
    t2 = await add_text(client, sp, p, "새 문단")
    clock.tick(MIN)
    vs = (await _history(client, p))["versions"]
    res = await call(client, "getVersionPreview", {"snapshotId": vs[0]["id"]})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["id"] == vs[0]["id"]
    ids = [b["id"] for b in body["blocks"]]
    assert ids[0] == p and t in ids and t2 in ids
    assert set(body["changedBlockIds"]) >= {p, t2}
    assert t not in body["changedBlockIds"]
    assert body["databases"] == []
    # 가장 오래된 버전은 비교할 앞 버전이 없다
    oldest = (await call(client, "getVersionPreview", {"snapshotId": vs[-1]["id"]})).json()
    assert oldest["changedBlockIds"] == []
    assert t2 not in [b["id"] for b in oldest["blocks"]]


async def test_preview_hides_unreadable_subpage(client, db, hws, clock):
    sp, p = hws["space"], hws["P"]
    c = await add_page(client, sp, p, "비밀 하위")
    await set_fields(db, "block", c, permissions_unlinked=True, permissions=[perm(hws["u1"], "editor")])
    await add_permissions(db, p, perm(hws["u2"], "read_and_write"))
    await _snap_now(db, p, clock.tick(MIN), [hws["u1"]])
    await as_user(client, "kim@example.com")
    vs = (await _history(client, p))["versions"]
    body = (await call(client, "getVersionPreview", {"snapshotId": vs[0]["id"]})).json()
    ids = [b["id"] for b in body["blocks"]]
    assert c not in ids
    root = next(b for b in body["blocks"] if b["id"] == p)
    assert c not in root["content"]
    assert "비밀 하위" not in str(body)
    # 영구 삭제된 하위 페이지도 버전에 담긴 공유로 판단한다
    from sqlalchemy import delete

    from app.records.store import records

    await db.execute(delete(records).where(records.c.id == c))
    await db.commit()
    body = (await call(client, "getVersionPreview", {"snapshotId": vs[0]["id"]})).json()
    assert "비밀 하위" not in str(body)


async def test_preview_redacts_row_page_values(client, db, hws, clock):
    sp, p = hws["space"], hws["P"]
    schema = {
        "title": {"name": "이름", "type": "title"},
        "pay": {"name": "급여", "type": "number", "property_permissions": {"default_access": "none"}},
    }
    d = await create_database(client, sp, p, schema=schema, rows=[{"title": "행", "props": {"pay": text("5")}}])
    row = d["rows"][0]
    await add_permissions(db, p, perm(hws["u2"], "read_and_write"))
    await _snap_now(db, row, clock.tick(MIN), [hws["u1"]])
    await as_user(client, "kim@example.com")
    vs = (await _history(client, row))["versions"]
    body = (await call(client, "getVersionPreview", {"snapshotId": vs[-1]["id"]})).json()
    props = next(b for b in body["blocks"] if b["id"] == row)["properties"]
    assert "pay" not in props and "title" in props
    # 데이터베이스가 있는 페이지 미리보기는 행 값을 보내지 않고, 복원할 일만 알린다
    vs = (await _history(client, p))["versions"]
    body = (await call(client, "getVersionPreview", {"snapshotId": vs[0]["id"]})).json()
    assert all(set(x) <= {"blockId", "name", "status", "reason", "owned", "rows", "inline"} for x in body["databases"])
    item = body["databases"][0]
    assert item["blockId"] == d["block"] and item["inline"] is True and item["owned"] is True
    assert item["status"] == "unchanged" and item["reason"] == "이 데이터베이스를 복원하려면 전체 권한이 필요합니다."
    row_rec = await get_record(db, "block", row)
    assert row_rec["properties"]["pay"] == text("5")
