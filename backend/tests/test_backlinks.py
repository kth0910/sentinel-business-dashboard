# 백링크(원본 handlers.ts listBacklinks, security.test.ts S-08)와 동기화 블록 참조(원본 blocks.ts getTransclusionReferences).
from sqlalchemy import text as sql

from app.databases.subitems import encode_relation
from app.records.store import new_id
from app.search.index import reindex_all
from app.search.links import link_targets
from tests.db_fixtures import as_user, call, create_database, dbws, text  # noqa: F401
from tests.members_fixtures import mws  # noqa: F401
from tests.search_fixtures import make_page
from tests.test_apply_changes import apply, op, tx


def test_link_targets():
    b = {"alive": True, "properties": {"title": [["‣", [["p", "a"]]], [" "], ["‣", [["p", "b", "s"]]]]}}
    assert link_targets(b) == {("page", "a"), ("page", "b")}
    row = {"alive": True, "parent_table": "collection", "properties": {"rel": encode_relation(["c"], "s")}}
    assert ("page", "c") in link_targets(row)
    ref = {"alive": True, "type": "transclusion_reference", "format": {"transclusion_reference_pointer": {"id": "x"}}}
    assert link_targets(ref) == {("sync", "x")}
    assert link_targets({**b, "alive": False}) == set()
    assert link_targets({"alive": True, "properties": {"title": [["‣", [["p", "../x"]]]]}}) == set()


async def _block(client, s, parent, block):
    bid = new_id()
    res = await apply(client, tx(
        op("block", bid, [], "set", {"id": bid, "parent_id": parent, "parent_table": "block", "alive": True, "space_id": s, **block}, space_id=s),
        op("block", parent, ["content"], "listAfter", {"id": bid}, space_id=s),
    ))
    assert res.status_code == 200, res.text
    return bid


def _mention(target, s):
    return {"type": "text", "properties": {"title": [["보기 "], ["‣", [["p", target, s]]]]}}


async def _backlinks(client, target):
    res = await call(client, "listBacklinks", {"block": {"id": target}})
    assert res.status_code == 200, res.text
    return res.json()


async def _setup_backlinks(client, dbws):
    s, home = dbws["space"], dbws["team_home"]
    t = (await make_page(client, s, home, "T"))["page"]
    a = (await make_page(client, s, home, "A"))["page"]
    mention = await _block(client, s, a, _mention(t, s))
    schema = {"title": {"name": "이름", "type": "title"}, "rel": {"name": "관계", "type": "relation", "collection_id": "other"}}
    d = await create_database(client, s, home, schema=schema, rows=[{"title": "행", "props": {"rel": encode_relation([t], s)}}])
    return {"t": t, "a": a, "mention": mention, "row": d["rows"][0]}


async def test_backlinks(client, db, dbws):
    s = dbws["space"]
    x = await _setup_backlinks(client, dbws)
    await as_user(client, "kim@example.com")
    body = await _backlinks(client, x["t"])
    assert {b["block_id"] for b in body["backlinks"]} == {x["mention"], x["row"]}
    assert all(b["mentioned_from"] == {"type": "block_id", "block_id": b["block_id"]} for b in body["backlinks"])
    assert x["a"] in body["recordMap"]["block"]
    await as_user(client, "hong@example.com")
    # 페이지를 휴지통에 보내도 살아 있는 텍스트는 남는다(원본과 같음)
    res = await apply(client, tx(op("block", x["a"], [], "update", {"alive": False}, space_id=s)))
    assert res.status_code == 200, res.text
    assert x["mention"] in {b["block_id"] for b in (await _backlinks(client, x["t"]))["backlinks"]}
    res = await apply(client, tx(op("block", x["mention"], [], "update", {"alive": False}, space_id=s)))
    assert res.status_code == 200, res.text
    assert {b["block_id"] for b in (await _backlinks(client, x["t"]))["backlinks"]} == {x["row"]}


async def test_backlink_removed_with_mention(client, db, dbws):
    s = dbws["space"]
    x = await _setup_backlinks(client, dbws)
    res = await apply(client, tx(op("block", x["mention"], ["properties", "title"], "set", [["멘션 없음"]], space_id=s)))
    assert res.status_code == 200, res.text
    assert {b["block_id"] for b in (await _backlinks(client, x["t"]))["backlinks"]} == {x["row"]}


async def test_backlinks_permissions(client, db, dbws):
    s = dbws["space"]
    t = (await make_page(client, s, dbws["team_home"], "T"))["page"]
    hidden = await _block(client, s, dbws["private"], _mention(t, s))
    assert hidden in {b["block_id"] for b in (await _backlinks(client, t))["backlinks"]}
    await as_user(client, "kim@example.com")
    assert await _backlinks(client, dbws["private"]) == {"backlinks": [], "recordMap": {}}
    assert hidden not in {b["block_id"] for b in (await _backlinks(client, t))["backlinks"]}
    assert await _backlinks(client, "../x") == {"backlinks": [], "recordMap": {}}
    await call(client, "signOut")
    client.cookies.clear()
    assert (await call(client, "listBacklinks", {"block": {"id": t}})).status_code == 401


async def _refs(client, block_id):
    return await call(client, "getTransclusionReferences", {"blockId": block_id})


async def test_transclusion_references(client, db, dbws):
    s, home = dbws["space"], dbws["team_home"]
    c = await _block(client, s, home, {"type": "transclusion_container"})
    ref = {"type": "transclusion_reference", "format": {"transclusion_reference_pointer": {"id": c, "table": "block", "spaceId": s}}}
    a = (await make_page(client, s, home, "A"))["page"]
    b = (await make_page(client, s, home, "B"))["page"]
    ra, rb = await _block(client, s, a, ref), await _block(client, s, b, ref)
    await as_user(client, "kim@example.com")
    body = (await _refs(client, c)).json()
    assert {(r["id"], r["pageId"]) for r in body["references"]} == {(ra, a), (rb, b)}
    assert {a, b} <= set(body["recordMap"]["block"])
    await as_user(client, "hong@example.com")
    res = await apply(client, tx(
        op("block", home, ["content"], "listRemove", {"id": b}, space_id=s),
        op("block", b, [], "update", {"parent_id": dbws["private"], "parent_table": "block"}, space_id=s),
        op("block", dbws["private"], ["content"], "listAfter", {"id": b}, space_id=s),
    ))
    assert res.status_code == 200, res.text
    await as_user(client, "kim@example.com")
    body = (await _refs(client, c)).json()
    assert {(r["id"], r["pageId"]) for r in body["references"]} == {(ra, a)}
    assert (await _refs(client, "없는-블록")).json() == {"references": [], "recordMap": {}}
    await as_user(client, "hong@example.com")
    hidden = await _block(client, s, dbws["private"], {"type": "transclusion_container"})
    await as_user(client, "kim@example.com")
    res = await _refs(client, hidden)
    assert res.status_code == 403 and "이 블록을 볼 권한이 없습니다." in res.text


async def test_reindex_restores_links(client, db, dbws):
    x = await _setup_backlinks(client, dbws)
    before = {b["block_id"] for b in (await _backlinks(client, x["t"]))["backlinks"]}
    assert before == {x["mention"], x["row"]}
    await db.execute(sql("DELETE FROM block_links"))
    await db.commit()
    assert (await _backlinks(client, x["t"]))["backlinks"] == []
    await reindex_all(db)
    assert {b["block_id"] for b in (await _backlinks(client, x["t"]))["backlinks"]} == before
