"""휴지통: getTrashFiltered(편집 권한 있는 페이지만, 읽을 수 없는 조상 제목 비움), deleteBlocksPermanently."""
from sqlalchemy import func, insert, select

from app.files.refs import file_refs
from app.files.store import files
from app.history.store import page_activity, page_snapshots, page_views, snapshot_bookmarks
from app.records.store import get_record, new_id, records
from app.search.index import block_links, search_index
from tests.comment_fixtures import add_thread
from tests.db_fixtures import add_permissions, create_database, set_fields, text
from tests.history_fixtures import (  # noqa: F401  (픽스처)
    MIN,
    add_page,
    add_text,
    clock,
    hws,
    set_title,
)
from tests.members_fixtures import as_user, call, mws  # noqa: F401
from tests.share_fixtures import perm
from tests.test_apply_changes import apply, op, tx


async def _trash(db, block_id, at=1, by=None):
    await set_fields(db, "block", block_id, alive=False, deleted_time=at, **({"deleted_by_id": by} if by else {}))


async def _list(client, space_id, **filters):
    res = await call(client, "getTrashFiltered", {"spaceId": space_id, **filters})
    assert res.status_code == 200, res.text
    return res.json()


async def _delete(client, *ids):
    res = await call(client, "deleteBlocksPermanently", {"blockIds": list(ids)})
    assert res.status_code == 200, res.text


async def test_trash_lists_top_deleted_pages(client, db, hws, clock):
    sp, p = hws["space"], hws["P"]
    a = await add_page(client, sp, p, "가")
    a1 = await add_page(client, sp, a, "가-1")
    await _trash(db, a1, 5)
    await _trash(db, a, 6, hws["u1"])
    await set_fields(db, "block", a, last_edited_by_id=hws["u1"])
    body = await _list(client, sp)
    assert [x["id"] for x in body["pages"]] == [a]  # 지운 하위 트리의 맨 위만
    row = body["pages"][0]
    assert row["path"] == [{"id": p, "table": "block", "title": "보고서"}]
    assert row["deletedTime"] == 6 and row["canDelete"] is True
    assert a in body["recordMap"]["block"] and p in body["recordMap"]["block"]
    assert hws["u1"] in body["recordMap"]["lit_user"]
    assert (await call(client, "getTrashFiltered", {})).status_code == 400


async def test_trash_filters(client, db, hws, clock):
    sp, p = hws["space"], hws["P"]
    a = await add_page(client, sp, p, "주간 보고")
    b = await add_page(client, sp, p, "회의 메모")
    t = await add_page(client, sp, hws["team_home"], "팀 문서")
    for x in (a, b, t):
        await _trash(db, x)
    assert [x["id"] for x in (await _list(client, sp, query="보고"))["pages"]] == [a]
    assert {x["id"] for x in (await _list(client, sp, ancestorId=p))["pages"]} == {a, b}
    team_rows = (await _list(client, sp, teamIds=[hws["team"]]))["pages"]
    assert [x["id"] for x in team_rows] == [t]
    assert team_rows[0]["path"][0]["table"] == "team"
    await set_fields(db, "block", b, last_edited_by_id=hws["u2"])
    assert [x["id"] for x in (await _list(client, sp, editedBy=[hws["u2"]]))["pages"]] == [b]
    assert len((await _list(client, sp, limit=1))["pages"]) == 1


async def test_trash_lists_only_editable(client, db, hws, clock):
    sp, p = hws["space"], hws["P"]
    q = await add_page(client, sp, p, "공유 문서")
    await add_permissions(db, p, perm(hws["u2"], "reader"))
    await _trash(db, q)
    await as_user(client, "kim@example.com")
    assert (await _list(client, sp))["pages"] == []  # 읽기만 있는 사람에게는 안 보인다
    await as_user(client, "hong@example.com")
    await set_fields(db, "block", p, permissions=[perm(hws["u1"], "editor"), perm(hws["u2"], "read_and_write")])
    await as_user(client, "kim@example.com")
    rows = (await _list(client, sp))["pages"]
    assert [x["id"] for x in rows] == [q] and rows[0]["canDelete"] is False  # 만든 사람이 아님
    await as_user(client, "lee@example.com")
    assert (await _list(client, sp))["pages"] == []


async def test_trash_path_hides_unreadable_titles(client, db, hws, clock):
    sp, p = hws["space"], hws["P"]
    x = await add_page(client, sp, p, "넘겨줄 문서")
    await set_fields(db, "block", x, permissions_unlinked=True,
                     permissions=[perm(hws["u1"], "editor"), perm(hws["u2"], "read_and_write")])
    await _trash(db, x)
    await as_user(client, "kim@example.com")
    body = await _list(client, sp)
    assert body["pages"][0]["path"] == [{"id": p, "table": "block", "title": ""}]
    assert p not in body["recordMap"].get("block", {})
    assert "보고서" not in str(body)


async def test_delete_permanently_rules(client, db, hws, clock):
    sp, p, t = hws["space"], hws["P"], hws["T"]
    mine = await add_page(client, sp, p, "내 문서")
    await set_fields(db, "block", p, permissions=[perm(hws["u1"], "editor"), perm(hws["u2"], "read_and_write")])
    await as_user(client, "kim@example.com")
    theirs = await add_page(client, sp, p, "김철수 문서")
    live = await add_page(client, sp, p, "살아 있는 문서")
    await _trash(db, mine)
    await _trash(db, theirs)
    await _trash(db, t)  # 문단은 휴지통 목록 대상이 아니다
    await _delete(client, mine, theirs, live, t, "없음", 3)
    assert await get_record(db, "block", mine) is not None  # 편집 권한이지만 만든 사람이 아님
    assert await get_record(db, "block", theirs) is None
    assert await get_record(db, "block", live) is not None
    assert await get_record(db, "block", t) is not None
    await as_user(client, "hong@example.com")
    await _delete(client, mine)
    assert await get_record(db, "block", mine) is None
    assert (await call(client, "deleteBlocksPermanently", {"blockIds": "x"})).json() == {}
    client.cookies.clear()
    assert (await call(client, "deleteBlocksPermanently", {"blockIds": [mine]})).status_code == 401


async def _count(db, table, col, ids):
    return (await db.execute(select(func.count()).select_from(table).where(col.in_(ids)))).scalar_one()


async def test_delete_removes_everything(client, db, hws, clock):
    sp, p = hws["space"], hws["P"]
    a = await add_page(client, sp, p, "지울 문서")
    t = await add_text(client, sp, a, "본문 줄")
    d = await create_database(client, sp, a, rows=[{"title": "행"}])
    row_text = await add_text(client, sp, d["rows"][0], "행 본문")
    did, cid = await add_thread(client, t, sp, text("댓글"))
    keep = await add_page(client, sp, p, "남는 문서")
    clock.tick(2 * MIN)
    await set_title(client, sp, t, "본문 고침")  # 버전·활동
    await call(client, "recordPageView", {"pageId": a})
    snap = (await db.execute(select(page_snapshots.c.id).where(page_snapshots.c.page_id == a))).scalars().first()
    await call(client, "bookmarkVersion", {"snapshotId": snap, "name": "이름"})
    await _trash(db, a)
    gone = [a, t, d["block"], d["rows"][0], row_text, d["collection"], d["view"], did, cid]
    assert await _count(db, records, records.c.id, gone) == len(gone)
    assert await _count(db, search_index, search_index.c.block_id, [t]) > 0
    await _delete(client, a)
    assert await _count(db, records, records.c.id, gone) == 0
    assert await _count(db, search_index, search_index.c.block_id, [a, t, row_text]) == 0
    assert await _count(db, block_links, block_links.c.block_id, [a, t]) == 0
    assert await _count(db, page_snapshots, page_snapshots.c.page_id, [a]) == 0
    assert await _count(db, page_activity, page_activity.c.page_id, [a, d["rows"][0]]) == 0
    assert await _count(db, page_views, page_views.c.page_id, [a]) == 0
    assert await _count(db, snapshot_bookmarks, snapshot_bookmarks.c.snapshot_id, [snap]) == 0
    assert await get_record(db, "block", keep) is not None
    assert await get_record(db, "block", p) is not None


async def test_delete_removes_file_refs(client, db, hws, clock):
    sp, p = hws["space"], hws["P"]
    fid = new_id()
    await db.execute(insert(files).values(
        id=fid, space_id=sp, user_id=hws["u1"], name="a.png", mime="image/png", size=1, sha256="0" * 64, created_time=1))
    await db.commit()
    a = await add_page(client, sp, p, "그림 문서")
    img = new_id()
    res = await apply(client, tx(
        op("block", img, [], "set", {"id": img, "type": "image", "properties": {"source": [[f"/files/{fid}/a.png"]]},
                                     "parent_id": a, "parent_table": "block", "alive": True, "space_id": sp}, space_id=sp),
        op("block", a, ["content"], "listAfter", {"id": img}, space_id=sp),
    ))
    assert res.status_code == 200, res.text
    assert await _count(db, file_refs, file_refs.c.record_id, [img]) == 1
    await _trash(db, a)
    await _delete(client, a)
    assert await _count(db, file_refs, file_refs.c.record_id, [img]) == 0


async def test_delete_follows_real_children_only(client, db, hws, clock):
    sp, p = hws["space"], hws["P"]
    a = await add_page(client, sp, p, "가")
    b = await add_page(client, sp, hws["team_home"], "남의 페이지")
    tb = await add_text(client, sp, hws["team_home"], "팀 문단")
    # content에만 적힌(부모가 다른) 블록은 하위가 아니다
    await set_fields(db, "block", a, content=[b, tb])
    await _trash(db, a)
    await _delete(client, a)
    assert await get_record(db, "block", a) is None
    assert await get_record(db, "block", b) is not None
    assert await get_record(db, "block", tb) is not None


async def test_delete_removes_automations(client, db, hws, clock):
    """데이터베이스를 품은 페이지를 영구 삭제하면 그 데이터베이스의 자동화 레코드와 실행 기록도 지운다."""
    from app.automations.model import automation_runs
    from tests.test_automations import SCHEMA, edit_rule

    sp, p = hws["space"], hws["P"]
    a = await add_page(client, sp, p, "자동화 문서")
    d = await create_database(client, sp, a, schema=SCHEMA, rows=[{"title": "행"}])
    res = await call(client, "saveAutomation", {"collectionId": d["collection"], "automation": edit_rule("note", "끝")})
    assert res.status_code == 200, res.text
    aid = res.json()["automationId"]
    await db.execute(insert(automation_runs).values(id=new_id(), automation_id=aid, time=1, status="success"))
    await db.commit()
    await _trash(db, a)
    await _delete(client, a)
    assert await get_record(db, "automation", aid) is None
    assert await _count(db, automation_runs, automation_runs.c.automation_id, [aid]) == 0


async def test_delete_removes_visits_and_follows(client, db, hws, clock):
    """영구 삭제한 페이지를 가리키는 방문 기록(page_visit)과 알림 받기 설정(follow)도 지운다."""
    sp, p = hws["space"], hws["P"]
    a = await add_page(client, sp, p, "방문한 문서")
    assert (await call(client, "markPageVisited", {"block": {"id": a}})).status_code == 200
    assert (await call(client, "setPageNotifySettings", {"pageId": a, "level": "all_comments"})).status_code == 200
    assert (await call(client, "markPageVisited", {"block": {"id": p}})).status_code == 200

    async def count(tbl, cond):
        return (await db.execute(select(func.count()).select_from(records).where(records.c.tbl == tbl, cond))).scalar()

    assert await count("page_visit", records.c.parent_id == a) == 1
    assert await count("follow", records.c.data["navigable_block_id"].astext == a) == 1
    await _trash(db, a)
    await _delete(client, a)
    assert await count("page_visit", records.c.parent_id == a) == 0
    assert await count("follow", records.c.data["navigable_block_id"].astext == a) == 0
    assert await count("page_visit", records.c.parent_id == p) == 1  # 다른 페이지 방문 기록은 남는다
