# 검색 색인 유지: 모든 쓰기 통로가 같은 트랜잭션에서 색인을 고치고, 거절되면 남지 않고, 다시 채우기가 같은 결과를 낸다.
import subprocess
import sys

from sqlalchemy import create_engine, select, text as sql

from app.config import get_settings
from app.records.serverwrite import ServerWrite
from app.records.store import get_record, new_id, search_index
from app.search.index import reindex_all
from tests.db_fixtures import as_user, call, create_database, dbws, private_page, set_fields, text  # noqa: F401
from tests.members_fixtures import mws  # noqa: F401
from tests.search_fixtures import count_sql, index_rows_of, make_page
from tests.test_apply_changes import apply, op, tx


def test_migration_creates_search_index(test_database_url_env):
    r = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], env=test_database_url_env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    engine = create_engine(get_settings().test_database_url)
    try:
        with engine.connect() as conn:
            assert conn.execute(sql("SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm'")).first()
            tables = {r[0] for r in conn.execute(sql("SELECT table_name FROM information_schema.tables"))}
            assert {"search_index", "block_links"} <= tables
            names = {r[0] for r in conn.execute(sql("SELECT indexname FROM pg_indexes"))}
            assert {"ix_search_index_text_trgm", "ix_search_index_space_id", "ix_records_page_visit_user", "ix_block_links_target"} <= names
    finally:
        engine.dispose()
    r = subprocess.run([sys.executable, "-m", "alembic", "downgrade", "base"], env=test_database_url_env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


async def test_apply_indexes_blocks(client, db, dbws):
    s = dbws["space"]
    made = await make_page(client, s, dbws["team_home"], "주간 회의록", "매출 보고서 초안")
    assert await index_rows_of(db, made["page"]) == {("page", "주간 회의록")}
    bid = made["blocks"][0]
    assert await index_rows_of(db, bid) == {("block", "매출 보고서 초안")}
    res = await apply(client, tx(op("block", bid, ["properties", "title"], "set", [["수정본"]], space_id=s)))
    assert res.status_code == 200, res.text
    assert await index_rows_of(db, bid) == {("block", "수정본")}


async def test_every_write_path_indexes(client, db, mws):
    # createWorkspace 시드(자식부터 저장)
    welcome = await private_page(client)
    assert ("page", "Sentinel Workspace에 오신 것을 환영합니다") in await index_rows_of(db, welcome)
    first = (await get_record(db, "block", welcome))["content"][0]
    assert await index_rows_of(db, first) == {("block", "👋 Sentinel Workspace에 오신 것을 환영합니다. 이 페이지는 마음껏 연습해 봐도 됩니다.")}
    # seed.save
    await set_fields(db, "block", mws["team_home"], properties={"title": [["새 이름"]]})
    assert await index_rows_of(db, mws["team_home"]) == {("page", "새 이름")}
    # ServerWrite
    bid = new_id()
    async with ServerWrite(db) as w:
        await w.save("block", {
            "id": bid, "type": "page", "properties": {"title": [["서버 쓰기"]]}, "alive": True,
            "space_id": mws["space"], "parent_id": mws["space"], "parent_table": "space",
        })
    assert await index_rows_of(db, bid) == {("page", "서버 쓰기")}


async def test_row_property_rows(client, db, dbws):
    schema = {
        "title": {"name": "이름", "type": "title"},
        "notes": {"name": "메모", "type": "text"},
        "tag": {"name": "태그", "type": "select", "options": [{"id": "o1", "value": "옵션"}]},
    }
    made = await create_database(client, dbws["space"], dbws["private"], schema=schema, rows=[
        {"title": "Alpha", "props": {"notes": text("apple pie"), "tag": text("옵션")}},
    ])
    assert await index_rows_of(db, made["rows"][0]) == {("page", "Alpha"), ("prop:notes", "apple pie"), ("prop:tag", "옵션")}


async def test_trashed_block_unindexed(client, db, dbws):
    s = dbws["space"]
    bid = (await make_page(client, s, dbws["team_home"], "P", "지울 글"))["blocks"][0]
    res = await apply(client, tx(op("block", bid, [], "update", {"alive": False}, space_id=s)))
    assert res.status_code == 200, res.text
    assert await index_rows_of(db, bid) == set()
    res = await apply(client, tx(op("block", bid, [], "update", {"alive": True}, space_id=s)))
    assert res.status_code == 200, res.text
    assert await index_rows_of(db, bid) == {("block", "지울 글")}


async def test_rejected_call_leaves_no_index(client, db, dbws):
    s = dbws["space"]
    await as_user(client, "kim@example.com")
    bid = new_id()
    res = await apply(client, tx(op("block", bid, [], "set", {
        "id": bid, "type": "text", "properties": {"title": [["몰래 쓴 글"]]}, "parent_id": dbws["private"],
        "parent_table": "block", "alive": True, "space_id": s,
    }, space_id=s)))
    assert res.status_code == 403, res.text
    assert await index_rows_of(db, bid) == set()


async def test_group_mention_indexed(client, db, dbws):
    s = dbws["space"]
    res = await call(client, "createGroup", {"spaceId": s, "name": "영업", "memberIds": [dbws["u1"]]})
    assert res.status_code == 200, res.text
    gid = res.json()["group"]["id"]
    bid = new_id()
    res = await apply(client, tx(
        op("block", bid, [], "set", {
            "id": bid, "type": "text", "properties": {"title": [["확인 "], ["‣", [["g", gid, s]]]]},
            "parent_id": dbws["team_home"], "parent_table": "block", "alive": True, "space_id": s,
        }, space_id=s),
        op("block", dbws["team_home"], ["content"], "listAfter", {"id": bid}, space_id=s),
    ))
    assert res.status_code == 200, res.text
    assert await index_rows_of(db, bid) == {("block", "확인 @영업")}


async def test_apply_indexes_in_one_batch(client, db, dbws, test_engine):
    with count_sql(test_engine.sync_engine, "search_index") as n, count_sql(test_engine.sync_engine, "block_links") as links:
        await make_page(client, dbws["space"], dbws["team_home"], "큰 페이지", *[f"줄 {i}" for i in range(200)])
    assert n.value == 2
    assert links.value == 1  # 지우기 1(가리키는 대상이 없어 넣기는 없음)


async def _all_rows(db) -> set[tuple]:
    res = await db.execute(select(search_index.c.block_id, search_index.c.kind, search_index.c.space_id, search_index.c.text))
    return {tuple(r) for r in res}


async def test_reindex_all_idempotent(client, db, dbws):
    await make_page(client, dbws["space"], dbws["team_home"], "주간 회의록", "매출")
    before = await _all_rows(db)
    await db.execute(sql("DELETE FROM search_index"))
    await db.execute(sql("INSERT INTO search_index (block_id, kind, space_id, text) VALUES ('ghost', 'block', NULL, '유령')"))
    await db.commit()
    n = await reindex_all(db, batch=3)
    blocks = (await db.execute(sql("SELECT count(*) FROM records WHERE tbl = 'block'"))).scalar_one()
    assert n == blocks
    after = await _all_rows(db)
    assert after == before
    assert not any(r[0] == "ghost" for r in after)
    await reindex_all(db, batch=3)
    assert await _all_rows(db) == before
