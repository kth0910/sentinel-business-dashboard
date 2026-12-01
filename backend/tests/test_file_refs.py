# 파일 참조 기록(file_refs): 레코드에 들어간 `/files/<id>` 주소를 모든 쓰기 통로에서 같은 트랜잭션에 쌓고,
# applyChanges로 새 참조를 만들 때는 그 파일을 지금 읽을 수 있어야 한다.
import subprocess
import sys

from sqlalchemy import create_engine, select, text as sql

from app.config import get_settings
from app.files.refs import file_refs, reindex_all, refs_of
from app.files.store import store_bytes
from app.records.seed import space_view_of
from app.records.serverwrite import ServerWrite
from app.records.store import get_record, new_id
from tests.db_fixtures import add_permissions, as_user, call, dbws, set_fields, text  # noqa: F401
from tests.file_fixtures import PNG_1PX, upload, upload_dir  # noqa: F401  (upload_dir는 픽스처)
from tests.members_fixtures import hooks, mws  # noqa: F401
from tests.search_fixtures import count_sql
from tests.test_apply_changes import apply, op, tx

DENIED = "읽을 수 없는 파일은 넣을 수 없습니다."


def image_ops(space_id: str, parent_id: str, url: str, bid: str | None = None) -> tuple[str, list[dict]]:
    """화면 이미지 블록처럼 `properties.source`·`format.display_source`에 파일 주소를 넣은 블록 하나."""
    bid = bid or new_id()
    return bid, [
        op("block", bid, [], "set", {
            "id": bid, "type": "image", "properties": {"source": [[url]]}, "format": {"display_source": url},
            "parent_id": parent_id, "parent_table": "block", "alive": True, "space_id": space_id,
        }, space_id=space_id),
        op("block", parent_id, ["content"], "listAfter", {"id": bid}, space_id=space_id),
    ]


async def add_image(client, space_id: str, parent_id: str, url: str):
    bid, ops = image_ops(space_id, parent_id, url)
    res = await apply(client, tx(*ops))
    return bid, res


async def uploaded(client) -> tuple[str, str]:
    """지금 로그인한 사람이 PNG 하나를 올린다 → (파일 ID, 주소)."""
    res = await upload(client, PNG_1PX)
    assert res.status_code == 200, res.text
    return res.json()["id"], res.json()["url"]


async def ref_rows(db, file_id: str | None = None) -> set[tuple]:
    q = select(file_refs.c.file_id, file_refs.c.tbl, file_refs.c.record_id, file_refs.c.prop_id)
    if file_id:
        q = q.where(file_refs.c.file_id == file_id)
    return {tuple(r) for r in await db.execute(q)}


async def own_private_page(client, db, space_id: str, user_id: str) -> str:
    """지금 로그인한 사람의 개인 페이지(공간 직속, 본인만 user_permission)를 화면처럼 만든다."""
    pid = new_id()
    sv = await space_view_of(db, user_id, space_id)
    res = await apply(client, tx(
        op("block", pid, [], "set", {
            "id": pid, "type": "page", "properties": {"title": text("내 개인 페이지")}, "parent_id": space_id,
            "parent_table": "space", "alive": True, "space_id": space_id,
            "permissions": [{"type": "user_permission", "user_id": user_id, "role": "editor"}],
        }, space_id=space_id),
        op("space_view", sv["id"], ["private_pages"], "listAfter", {"id": pid}, space_id=space_id),
    ))
    assert res.status_code == 200, res.text
    return pid


def test_migration_creates_file_refs(test_database_url_env):
    r = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], env=test_database_url_env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    engine = create_engine(get_settings().test_database_url)
    try:
        with engine.connect() as conn:
            tables = {r[0] for r in conn.execute(sql("SELECT table_name FROM information_schema.tables"))}
            assert "file_refs" in tables
            names = {r[0] for r in conn.execute(sql("SELECT indexname FROM pg_indexes WHERE tablename = 'file_refs'"))}
            assert {"ix_file_refs_tbl_record_id", "ix_file_refs_file_id_created_time"} <= names
    finally:
        engine.dispose()
    r = subprocess.run([sys.executable, "-m", "alembic", "downgrade", "base"], env=test_database_url_env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_refs_of():
    a, b, c = new_id(), new_id(), new_id()
    block = {"id": "b1", "type": "image", "parent_table": "block",
             "properties": {"source": [[f"/files/{a}/a.png"]]}, "format": {"page_cover": f"/files/{b}/b.png"}}
    assert refs_of("block", block) == {(a, ""), (b, "")}
    row = {"id": "r1", "type": "page", "parent_table": "collection", "properties": {
        "title": [["보기", [["a", f"/files/{a}/a.png"]]]],
        "doc": [["b.pdf", [["a", f"/files/{b}/b.pdf"]]]],
    }}
    assert refs_of("block", row) == {(a, ""), (b, "doc")}
    space = {"id": "s1", "settings": {"custom_emojis": [{"id": "e1", "name": "웃음", "url": f"/files/{c}/c.png"}]}}
    assert refs_of("space", space) == {(c, "")}
    assert refs_of("block", {"id": "x", "properties": {"title": [["주소 없음"]]}}) == set()
    # 대문자로 적힌 주소도 소문자 ID로
    assert refs_of("comment", {"id": "c1", "text": [["첨부", [["a", f"/files/{a.upper()}/a.png"]]]]}) == {(a, "")}


async def test_apply_records_refs(client, db, dbws, upload_dir):
    s = dbws["space"]
    fid, url = await uploaded(client)
    bid, res = await add_image(client, s, dbws["private"], url)
    assert res.status_code == 200, res.text
    assert await ref_rows(db, fid) == {(fid, "block", bid, "")}
    row = (await db.execute(select(file_refs).where(file_refs.c.file_id == fid))).mappings().one()
    assert row["space_id"] == s and row["created_time"] > 0
    # 값에서 주소를 지워도 참조는 남는다(쌓기만)
    res = await apply(client, tx(
        op("block", bid, ["properties", "source"], "set", [], space_id=s),
        op("block", bid, ["format", "display_source"], "set", None, space_id=s),
    ))
    assert res.status_code == 200, res.text
    assert await ref_rows(db, fid) == {(fid, "block", bid, "")}


async def test_new_reference_needs_read(client, db, dbws, upload_dir):
    s = dbws["space"]
    fid, url = await uploaded(client)
    _, res = await add_image(client, s, dbws["private"], url)
    assert res.status_code == 200, res.text
    await as_user(client, "kim@example.com")
    mine = await own_private_page(client, db, s, dbws["u2"])
    bid, ops = image_ops(s, mine, url)
    res = await apply(client, tx(*ops))
    assert res.status_code == 403, res.text
    assert res.json()["message"] == DENIED
    assert await get_record(db, "block", bid) is None
    assert all(r[2] != bid for r in await ref_rows(db))
    assert mine not in [r[2] for r in await ref_rows(db)]
    # u1이 그 페이지를 u2에게 읽기로 공유하면 넣을 수 있다
    await add_permissions(db, dbws["private"], {"type": "user_permission", "user_id": dbws["u2"], "role": "reader"})
    res = await apply(client, tx(*ops))
    assert res.status_code == 200, res.text
    assert (fid, "block", bid, "") in await ref_rows(db, fid)


async def test_undo_keeps_reference(client, db, dbws, upload_dir):
    s, page = dbws["space"], dbws["private"]
    await add_permissions(db, page, {"type": "user_permission", "user_id": dbws["u2"], "role": "read_and_write"})
    # 올린 사람만 받는 파일: u2는 이 파일을 읽을 수 없다
    stored = await store_bytes(db, "secret.png", PNG_1PX, dbws["u1"], s, "image/png", private=True)
    bid, res = await add_image(client, s, page, stored.url)
    assert res.status_code == 200, res.text
    await as_user(client, "kim@example.com")
    res = await apply(client, tx(op("block", bid, ["properties", "source"], "set", [], space_id=s)))
    assert res.status_code == 200, res.text
    # 되돌리기: 같은 블록에 같은 주소를 다시 넣는다(이미 있는 참조 줄이라 다시 보지 않는다)
    res = await apply(client, tx(op("block", bid, ["properties", "source"], "set", [[stored.url]], space_id=s)))
    assert res.status_code == 200, res.text
    # 다른 블록에 새로 넣는 것은 거절된다
    _, res = await add_image(client, s, page, stored.url)
    assert res.status_code == 403, res.text
    assert res.json()["message"] == DENIED


async def test_unknown_file_ids_ignored(client, db, dbws, upload_dir):
    ghost = new_id()
    bid, res = await add_image(client, dbws["space"], dbws["private"], f"/files/{ghost}/x.png")
    assert res.status_code == 200, res.text
    assert await ref_rows(db, ghost) == set()
    assert await get_record(db, "block", bid) is not None


async def test_every_write_path_records(client, db, dbws, upload_dir):
    s = dbws["space"]
    fid, url = await uploaded(client)
    # ServerWrite
    sw = new_id()
    async with ServerWrite(db) as w:
        await w.save("block", {
            "id": sw, "type": "image", "properties": {"source": [[url]]}, "alive": True,
            "space_id": s, "parent_id": dbws["private"], "parent_table": "block",
        })
    assert (fid, "block", sw, "") in await ref_rows(db, fid)
    # seed.save(set_fields): space 이모지 주소
    await set_fields(db, "space", s, settings={"custom_emojis": [{"id": "e1", "name": "웃음", "url": url}]})
    assert (fid, "space", s, "") in await ref_rows(db, fid)
    # duplicateBlock: 복제본 블록 ID로
    bid, res = await add_image(client, s, dbws["private"], url)
    assert res.status_code == 200, res.text
    res = await call(client, "duplicateBlock", {"blockId": bid})
    assert res.status_code == 200, res.text
    copy = res.json()["blockId"]
    assert copy != bid
    assert (fid, "block", copy, "") in await ref_rows(db, fid)


async def test_reindex_all_idempotent(client, db, dbws, upload_dir):
    s = dbws["space"]
    fid, url = await uploaded(client)
    await add_image(client, s, dbws["private"], url)
    await add_image(client, s, dbws["private"], url)
    await set_fields(db, "space", s, settings={"custom_emojis": [{"id": "e1", "name": "웃음", "url": url}]})
    before = await ref_rows(db)
    assert len(before) == 3
    await db.execute(sql("DELETE FROM file_refs"))
    await db.commit()
    n = await reindex_all(db, batch=2)
    assert n == 3
    assert await ref_rows(db) == before
    assert await reindex_all(db, batch=2) == 3
    assert await ref_rows(db) == before


async def test_refs_batched(client, db, dbws, upload_dir, test_engine, hooks):
    s = dbws["space"]
    _, url = await uploaded(client)
    ops = []
    for _ in range(50):
        ops += image_ops(s, dbws["private"], url)[1]
    with count_sql(test_engine.sync_engine, "INSERT INTO file_refs") as n:
        res = await apply(client, tx(*ops))
    assert res.status_code == 200, res.text
    assert n.value == 1
    assert len(await ref_rows(db)) == 50


# ---------- 서버 쓰기로 사용자 문자열이 레코드에 들어가는 RPC(참조 기록은 검사하지 않으므로 RPC가 먼저 본다) ----------

async def _secret_url(client, dbws) -> tuple[str, str]:
    """u1이 올려 u1의 개인 페이지에만 넣은 파일(u2는 읽을 수 없음) → (ID, 주소)."""
    fid, url = await uploaded(client)
    _, res = await add_image(client, dbws["space"], dbws["private"], url)
    assert res.status_code == 200, res.text
    return fid, url


async def _space_count(db) -> int:
    return (await db.execute(sql("SELECT count(*) FROM records WHERE tbl = 'space'"))).scalar_one()


async def test_create_workspace_icon_needs_read(client, db, dbws, upload_dir):
    fid, url = await _secret_url(client, dbws)
    await as_user(client, "kim@example.com")
    spaces = await _space_count(db)
    res = await call(client, "createWorkspace", {"name": "몰래", "icon": url})
    assert res.status_code == 403, res.text
    assert res.json()["message"] == DENIED
    res = await call(client, "createWorkspace", {"name": f"이름에 {url}"})
    assert res.status_code == 403, res.text
    assert await _space_count(db) == spaces
    assert {r[1] for r in await ref_rows(db, fid)} == {"block"}
    # 본인이 올린 아이콘은 통과
    mine, own_url = await uploaded(client)
    res = await call(client, "createWorkspace", {"name": "내 공간", "icon": own_url})
    assert res.status_code == 200, res.text
    assert (mine, "space", res.json()["spaceId"], "") in await ref_rows(db, mine)


async def test_group_name_needs_read(client, db, dbws, upload_dir):
    s = dbws["space"]
    fid, url = await _secret_url(client, dbws)
    await as_user(client, "kim@example.com")
    res = await call(client, "createGroup", {"spaceId": s, "name": f"그룹 {url}", "memberIds": [dbws["u2"]]})
    assert res.status_code == 403 and res.json()["message"] == DENIED, res.text
    res = await call(client, "createGroup", {"spaceId": s, "name": "영업", "memberIds": [dbws["u2"]]})
    assert res.status_code == 200, res.text
    gid = res.json()["group"]["id"]
    res = await call(client, "updateGroup", {"spaceId": s, "groupId": gid, "name": url})
    assert res.status_code == 403 and res.json()["message"] == DENIED, res.text
    assert {r[1] for r in await ref_rows(db, fid)} == {"block"}


async def test_access_request_message_needs_read(client, db, dbws, upload_dir, hooks):
    from tests.test_team_actions import _make_team

    fid, url = await _secret_url(client, dbws)
    team = await _make_team(client, dbws)
    await as_user(client, "kim@example.com")
    res = await call(client, "requestJoinTeam", {"teamId": team, "message": f"이것 좀 봐 주세요 {url}"})
    assert res.status_code == 403 and res.json()["message"] == DENIED, res.text
    assert {r[1] for r in await ref_rows(db, fid)} == {"block"}
    res = await call(client, "requestJoinTeam", {"teamId": team, "message": "들어가고 싶어요"})
    assert res.status_code == 200 and res.json()["requested"] is True, res.text
