"""이 버전으로 복원: apply_as_user 경로(권한·파일 참조 검사), 지금 값을 지키는 것, 데이터베이스 복원."""
from sqlalchemy import insert

from app.files.store import files
from app.history import record
from app.history.store import page_snapshots
from app.records.permissions import Lookup
from app.records.store import get_record, new_id
from tests.comment_fixtures import add_thread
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
from tests.test_apply_changes import apply, op, tx


async def _snap(db, page_id, at, uid):
    assert await record.take_snapshot(db, Lookup(db), page_id, [uid], at)
    await db.commit()
    return (await snapshots(db, page_id))[-1].id


async def _restore(client, snapshot_id, **extra):
    return await call(client, "restoreVersion", {"snapshotId": snapshot_id, **extra})


def _title(rec):
    return "".join(x[0] for x in (rec.get("properties") or {}).get("title") or [])


async def test_restore_text_and_removes_new_blocks(client, db, hws, clock):
    sp, p, t = hws["space"], hws["P"], hws["T"]
    base = await _snap(db, p, clock.tick(MIN), hws["u1"])
    clock.tick(MIN)
    await set_title(client, sp, t, "바뀐 줄")
    t2 = await add_text(client, sp, p, "새 문단")
    await add_permissions(db, p, perm(hws["u2"], "reader"))  # 버전 뒤에 바뀐 공유
    clock.tick(MIN)
    res = await _restore(client, base)
    assert res.status_code == 200, res.text
    assert res.json()["databasesUnchanged"] == 0
    assert t in res.json()["recordMap"]["block"]
    assert _title(await get_record(db, "block", t)) == "첫 줄"
    assert (await get_record(db, "block", t2))["alive"] is False
    page = await get_record(db, "block", p)
    assert t2 not in page["content"] and t in page["content"]
    # 공유·위치는 지금 값을 지킨다
    assert {"type": "user_permission", "user_id": hws["u2"], "role": "reader"}.items() <= next(
        x for x in page["permissions"] if x.get("user_id") == hws["u2"]).items()
    # 복원 전·후 상태가 버전으로 남는다(되돌릴 수 있게)
    snaps = await snapshots(db, p)
    assert [titles(s)[t] for s in snaps][-2:] == ["바뀐 줄", "첫 줄"]
    vs = (await call(client, "getVersionHistory", {"pageId": p})).json()["versions"]
    assert vs[0]["current"] is True


async def test_restore_needs_edit_and_live_page(client, db, hws, clock):
    sp, p = hws["space"], hws["P"]
    base = await _snap(db, p, clock.tick(MIN), hws["u1"])
    await add_permissions(db, p, perm(hws["u2"], "reader"))
    await as_user(client, "kim@example.com")
    assert (await _restore(client, base)).status_code == 403
    await as_user(client, "lee@example.com")
    assert (await _restore(client, base)).status_code == 404
    await as_user(client, "hong@example.com")
    assert (await _restore(client, "없음")).status_code == 404
    await set_fields(db, "block", p, alive=False)
    res = await _restore(client, base)
    assert res.status_code == 400
    assert res.json()["message"] == "휴지통에서 페이지를 먼저 복원하세요."


async def test_restore_leaves_unreadable_subpage(client, db, hws, clock):
    sp, p, t = hws["space"], hws["P"], hws["T"]
    c = await add_page(client, sp, p, "비밀 하위")
    await add_permissions(db, p, perm(hws["u2"], "read_and_write"))
    base = await _snap(db, p, clock.tick(MIN), hws["u1"])
    # 버전 뒤 하위 페이지 제목이 바뀌고 u2는 그 페이지를 못 보게 됨
    await set_title(client, sp, c, "새 제목")
    await set_fields(db, "block", c, permissions_unlinked=True, permissions=[perm(hws["u1"], "editor")])
    await as_user(client, "kim@example.com")
    clock.tick(MIN)
    await set_title(client, sp, t, "김철수 편집")
    clock.tick(MIN)
    res = await _restore(client, base)
    assert res.status_code == 200, res.text
    assert c not in res.json()["recordMap"].get("block", {})
    sub = await get_record(db, "block", c)
    assert _title(sub) == "새 제목" and sub["permissions_unlinked"] is True
    assert c in (await get_record(db, "block", p))["content"]
    assert _title(await get_record(db, "block", t)) == "첫 줄"


async def test_restore_brings_back_trashed_subpage(client, db, hws, clock):
    sp, p = hws["space"], hws["P"]
    c = await add_page(client, sp, p, "하위")
    t = await add_text(client, sp, c, "하위 본문")
    base = await _snap(db, p, clock.tick(MIN), hws["u1"])
    await set_fields(db, "block", c, alive=False, deleted_time=clock.t)
    await set_title(client, sp, t, "하위에서 고침")
    clock.tick(MIN)
    res = await _restore(client, base)
    assert res.status_code == 200, res.text
    assert (await get_record(db, "block", c))["alive"] is True
    # 하위 페이지의 내용은 그 페이지의 기록이라 건드리지 않는다
    assert _title(await get_record(db, "block", t)) == "하위에서 고침"


async def test_restore_rejects_unreadable_file(client, db, hws, clock):
    sp, p = hws["space"], hws["P"]
    fid = new_id()
    await db.execute(insert(files).values(
        id=fid, space_id=sp, user_id=hws["u3"], name="a.png", mime="image/png", size=1, sha256="0" * 64, created_time=1))
    # 버전에만 있는(지금은 없는) 이미지 블록이 남의 파일을 가리킨다
    page = await get_record(db, "block", p)
    img = {"id": new_id(), "type": "image", "properties": {"source": [[f"/files/{fid}/a.png"]]}, "parent_id": p,
           "parent_table": "block", "alive": True, "space_id": sp}
    data = {"blocks": [{**page, "content": [*page["content"], img["id"]]}, img]}
    sid = new_id()
    await db.execute(insert(page_snapshots).values(
        id=sid, page_id=p, space_id=sp, created_time=clock.t - 5 * MIN, author_ids=[hws["u1"]], data=data))
    await db.commit()
    res = await _restore(client, sid)
    assert res.status_code == 403
    assert await get_record(db, "block", img["id"]) is None


async def test_restore_database(client, db, hws, clock):
    sp, p = hws["space"], hws["P"]
    d = await create_database(client, sp, p, rows=[{"title": "행 1"}])
    row = d["rows"][0]
    base = await _snap(db, p, clock.tick(MIN), hws["u1"])
    clock.tick(MIN)
    await set_title(client, sp, row, "바뀐 행")
    extra = (await create_database(client, sp, p, rows=[]))["block"]  # 버전 뒤에 만든 데이터베이스
    new_row = new_id()

    res = await apply(client, tx(op("block", new_row, [], "set", {
        "id": new_row, "type": "page", "properties": {"title": text("새 행")}, "parent_id": d["collection"],
        "parent_table": "collection", "alive": True, "space_id": sp}, space_id=sp)))
    assert res.status_code == 200, res.text
    clock.tick(MIN)
    preview = (await call(client, "getVersionPreview", {"snapshotId": base})).json()
    by_id = {x["blockId"]: x for x in preview["databases"]}
    assert by_id[d["block"]]["status"] == "restored" and by_id[d["block"]]["rows"] == 1
    assert by_id[extra]["status"] == "removed"
    # 데이터베이스는 빼고 복원
    res = await _restore(client, base, restoreDatabases=False)
    assert res.status_code == 200, res.text
    assert _title(await get_record(db, "block", row)) == "바뀐 행"
    assert (await get_record(db, "block", extra))["alive"] is False
    # 데이터베이스도 복원: 행 값과 버전 뒤에 만든 행
    clock.tick(MIN)
    res = await _restore(client, base)
    assert res.status_code == 200, res.text
    assert _title(await get_record(db, "block", row)) == "행 1"
    assert (await get_record(db, "block", new_row))["alive"] is False


async def test_restore_database_needs_full_access(client, db, hws, clock):
    sp, p, t = hws["space"], hws["P"], hws["T"]
    d = await create_database(client, sp, p, rows=[{"title": "행 1"}])
    row = d["rows"][0]
    await add_permissions(db, p, perm(hws["u2"], "read_and_write"))
    base = await _snap(db, p, clock.tick(MIN), hws["u1"])
    clock.tick(MIN)
    await set_title(client, sp, row, "바뀐 행")
    await set_title(client, sp, t, "바뀐 줄")
    await as_user(client, "kim@example.com")
    clock.tick(MIN)
    res = await _restore(client, base)
    assert res.status_code == 200, res.text
    assert res.json()["databasesUnchanged"] == 1
    assert _title(await get_record(db, "block", row)) == "바뀐 행"
    assert _title(await get_record(db, "block", t)) == "첫 줄"


async def test_restore_full_page_database_needs_full_access(client, db, hws, clock):
    sp, p = hws["space"], hws["P"]
    d = await create_database(client, sp, p, rows=[{"title": "행 1"}], full_page=True)
    await add_permissions(db, d["block"], perm(hws["u2"], "read_and_write"))
    base = await _snap(db, d["block"], clock.tick(MIN), hws["u1"])
    await as_user(client, "kim@example.com")
    res = await _restore(client, base)
    assert res.status_code == 403
    assert res.json()["message"] == "이 데이터베이스를 복원하려면 전체 권한이 필요합니다."


async def test_restore_row_page_keeps_hidden_property(client, db, hws, clock):
    sp, p = hws["space"], hws["P"]
    schema = {
        "title": {"name": "이름", "type": "title"},
        "pay": {"name": "급여", "type": "number", "property_permissions": {"default_access": "none"}},
    }
    d = await create_database(client, sp, p, schema=schema, rows=[{"title": "행", "props": {"pay": text("5")}}])
    row = d["rows"][0]
    base = await _snap(db, row, clock.tick(MIN), hws["u1"])
    rec = await get_record(db, "block", row)
    await set_fields(db, "block", row, properties={**rec["properties"], "title": text("새 이름"), "pay": text("9")})
    await add_permissions(db, p, perm(hws["u2"], "read_and_write"))
    await as_user(client, "kim@example.com")
    clock.tick(MIN)
    res = await _restore(client, base)
    assert res.status_code == 200, res.text
    props = (await get_record(db, "block", row))["properties"]
    assert props["title"] == text("행")
    assert props["pay"] == text("9")  # 볼 수 없는 속성은 오늘 값
    assert "pay" not in res.json()["recordMap"]["block"][row]["value"]["value"]["properties"]


async def test_restore_keeps_new_unreadable_subpage_in_place(client, db, hws, clock):
    sp, p, t = hws["space"], hws["P"], hws["T"]
    await add_permissions(db, p, perm(hws["u2"], "read_and_write"))
    base = await _snap(db, p, clock.tick(MIN), hws["u1"])
    before = (await get_record(db, "block", p))["content"]
    assert before[-1] == t
    # 버전 뒤 u1이 만든, u2는 못 보는 하위 페이지
    s = await add_page(client, sp, p, "비공개 하위")
    await set_fields(db, "block", s, permissions_unlinked=True, permissions=[perm(hws["u1"], "editor")])
    t2 = await add_text(client, sp, p, "더한 줄")
    await as_user(client, "kim@example.com")
    clock.tick(MIN)
    res = await _restore(client, base)
    assert res.status_code == 200, res.text
    page = await get_record(db, "block", p)
    assert page["content"] == [*before, s]  # 지울 수 없는 블록은 지금 자리(앞 형제 t 뒤)에 남는다
    assert (await get_record(db, "block", s))["alive"] is True
    assert (await get_record(db, "block", t2))["alive"] is False


async def test_restore_with_permanently_deleted_subpage(client, db, hws, clock):
    sp, p = hws["space"], hws["P"]
    c = await add_page(client, sp, p, "하위")
    await add_text(client, sp, c, "하위 본문")
    tc = await add_text(client, sp, p, "댓글 단 줄")
    await add_thread(client, tc, sp, text("메모"))
    base = await _snap(db, p, clock.tick(MIN), hws["u1"])
    # 하위 페이지를 휴지통에서 영구 삭제하고, 댓글 단 줄은 다른 페이지로 옮긴 뒤 그 페이지째 영구 삭제
    await set_fields(db, "block", c, alive=False, deleted_time=1)
    assert (await call(client, "deleteBlocksPermanently", {"blockIds": [c]})).status_code == 200
    q = await add_page(client, sp, hws["team_home"], "옮긴 곳")
    await set_fields(db, "block", tc, parent_id=q)
    await set_fields(db, "block", q, content=[tc], alive=False, deleted_time=1)
    page = await get_record(db, "block", p)
    await set_fields(db, "block", p, content=[x for x in page["content"] if x != tc])
    assert (await call(client, "deleteBlocksPermanently", {"blockIds": [q]})).status_code == 200
    assert await get_record(db, "block", tc) is None
    clock.tick(MIN)
    res = await _restore(client, base)
    assert res.status_code == 200, res.text
    sub = await get_record(db, "block", c)
    assert sub["alive"] is True and sub["content"] == [] and _title(sub) == "하위"
    line = await get_record(db, "block", tc)
    assert line["alive"] is True and line["discussions"] == []


async def test_restore_leaves_block_moved_to_other_page(client, db, hws, clock):
    sp, p, t = hws["space"], hws["P"], hws["T"]
    base = await _snap(db, p, clock.tick(MIN), hws["u1"])
    q = await add_page(client, sp, hws["team_home"], "옮긴 곳")
    res = await apply(client, tx(
        op("block", p, ["content"], "listRemove", {"id": t}, space_id=sp),
        op("block", t, [], "update", {"parent_id": q, "parent_table": "block"}, space_id=sp),
        op("block", q, ["content"], "listAfter", {"id": t}, space_id=sp),
    ))
    assert res.status_code == 200, res.text
    clock.tick(MIN)
    res = await _restore(client, base)
    assert res.status_code == 200, res.text
    assert (await get_record(db, "block", t))["parent_id"] == q
    assert t not in (await get_record(db, "block", p))["content"]
    assert t in (await get_record(db, "block", q))["content"]
