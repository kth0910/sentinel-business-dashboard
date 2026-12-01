import pytest
from sqlalchemy import select

from app.records.serverwrite import ServerWrite
from app.records.store import new_id, records
from tests.comment_fixtures import add_thread, mention, reply_ops, thread_ops
from tests.db_fixtures import add_permissions, create_database, dbws, text  # noqa: F401
from tests.members_fixtures import as_user, call, hooks, mws  # noqa: F401
from tests.test_apply_changes import apply, op, tx

EMAILS = {"u1": "hong@example.com", "u2": "kim@example.com", "u3": "lee@example.com"}


async def notes(db, uid) -> list[dict]:
    q = select(records.c.data).where(records.c.tbl == "notification", records.c.data["user_id"].astext == uid)
    return list((await db.execute(q)).scalars())


async def notify(client, cid, **extra) -> dict:
    res = await call(client, "notifyComment", {"commentId": cid, **extra})
    assert res.status_code == 200, res.text
    return res.json()


@pytest.fixture
async def cn(db, dbws):
    """팀 홈 아래 텍스트 블록 B(u1이 만듦)."""
    b = new_id()
    async with ServerWrite(db) as w:
        await w.save("block", {"id": b, "type": "text", "space_id": dbws["space"], "alive": True,
                               "parent_id": dbws["team_home"], "parent_table": "block", "created_by_id": dbws["u1"]})
    return {**dbws, "B": b}


async def test_new_thread_notifies_creator_and_mentions(client, db, cn, hooks):
    s = cn["space"]
    await as_user(client, EMAILS["u2"])
    _, cid = await add_thread(client, cn["B"], s, [["봐 주세요 "], *mention(cn["u3"])])
    hooks.clear()
    assert await notify(client, cid) == {"notified": 2}
    [m] = await notes(db, cn["u3"])
    assert m["type"] == "mention"
    [c] = await notes(db, cn["u1"])
    assert c["type"] == "comment" and c["activity"]["kind"] == "comment"
    assert c["activity"]["page_id"] == cn["team_home"] and "@이영희" in c["activity"]["text"]
    assert await notes(db, cn["u2"]) == []
    assert hooks and all(origin is None for _, origin in hooks)


async def test_reply_notifies_participants(client, db, cn):
    s = cn["space"]
    did, _ = await add_thread(client, cn["B"], s, [["u1 토론"]])
    await as_user(client, EMAILS["u2"])
    ops, c2 = reply_ops(did, s, [["u2 답글"]])
    assert (await apply(client, tx(*ops))).status_code == 200
    await notify(client, c2)
    [n] = await notes(db, cn["u1"])
    assert n["activity"]["kind"] == "reply"
    await as_user(client, EMAILS["u3"])
    ops, c3 = reply_ops(did, s, [["u3 답글"]])
    assert (await apply(client, tx(*ops))).status_code == 200
    await notify(client, c3)
    assert len(await notes(db, cn["u1"])) == 2 and len(await notes(db, cn["u2"])) == 1


async def test_followers_and_levels(client, db, cn):
    s, home = cn["space"], cn["team_home"]
    await as_user(client, EMAILS["u3"])
    await call(client, "setPageNotifySettings", {"pageId": home, "level": "all_comments"})
    await as_user(client, EMAILS["u1"])
    await call(client, "setPageNotifySettings", {"pageId": home, "level": "replies_and_mentions"})
    await as_user(client, EMAILS["u2"])
    _, cid = await add_thread(client, cn["B"], s, [["새 토론"]])
    assert await notify(client, cid) == {"notified": 1}
    assert len(await notes(db, cn["u3"])) == 1 and await notes(db, cn["u1"]) == []


async def test_muted_and_edited_mentions(client, db, cn):
    s, u1 = cn["space"], cn["u1"]
    did, _ = await add_thread(client, cn["B"], s, [["u1 토론"]])
    assert (await apply(client, tx(op("discussion", did, ["muted_user_ids"], "set", [u1], space_id=s)))).status_code == 200
    await as_user(client, EMAILS["u2"])
    ops, c2 = reply_ops(did, s, [["답글"]])
    await apply(client, tx(*ops))
    assert await notify(client, c2) == {"notified": 0}
    ops, c3 = reply_ops(did, s, [["답글 "], *mention(u1)])
    await apply(client, tx(*ops))
    assert await notify(client, c3) == {"notified": 1}
    assert [n["type"] for n in await notes(db, u1)] == ["mention"]
    _, c4 = await add_thread(client, cn["B"], s, [["멘션 "], *mention(cn["u3"])])
    assert await notify(client, c4, editedMentionsOnly=True) == {"notified": 1}
    assert len(await notes(db, u1)) == 1


async def test_comment_notify_skips_no_access(client, db, cn):
    p, s = cn["private"], cn["space"]
    b = new_id()
    async with ServerWrite(db) as w:
        await w.save("block", {"id": b, "type": "text", "space_id": s, "alive": True, "parent_id": p,
                               "parent_table": "block"})
    await add_permissions(db, p, {"type": "user_permission", "user_id": cn["u2"], "role": "comment_only"})
    await as_user(client, EMAILS["u2"])
    _, cid = await add_thread(client, b, s, [["멘션 "], *mention(cn["u3"])])
    assert await notify(client, cid) == {"notified": 1}
    assert await notes(db, cn["u3"]) == []


async def test_property_thread_notify_hidden(client, db, cn):
    s = cn["space"]
    rule = {"type": "user_permission", "user_id": cn["u2"], "role": "reader"}
    d = await create_database(client, s, cn["private"], schema={
        "title": {"name": "이름", "type": "title"},
        "pay": {"name": "급여", "type": "number", "property_permissions": {"default_access": "none", "overrides": [rule]}},
    }, rows=[{"title": "행"}])
    await add_permissions(db, d["block"], {"type": "user_permission", "user_id": cn["u2"], "role": "comment_only"},
                          {"type": "user_permission", "user_id": cn["u3"], "role": "reader"})
    await as_user(client, EMAILS["u2"])
    _, cid = await add_thread(client, d["rows"][0], s, [["값 "], *mention(cn["u3"])], property_id="pay")
    await notify(client, cid)
    assert await notes(db, cn["u3"]) == []


async def test_suggestion_notify(client, db, cn):
    p, s = cn["private"], cn["space"]
    b = new_id()
    async with ServerWrite(db) as w:
        await w.save("block", {"id": b, "type": "text", "space_id": s, "alive": True, "parent_id": p,
                               "parent_table": "block", "properties": {"title": [["첫 줄"]]}})
    await add_permissions(db, p, {"type": "user_permission", "user_id": cn["u2"], "role": "comment_only"})
    await as_user(client, EMAILS["u2"])
    ops, did, cid = thread_ops(b, s, [["추가"]], dtype="suggestion", comment_extra={"suggestion": True})
    ops.append(op("block", b, ["properties", "title"], "set", [["첫 줄"], ["추가", [["si", did]]]], space_id=s))
    assert (await apply(client, tx(*ops))).status_code == 200
    await notify(client, cid)
    [n] = await notes(db, cn["u1"])
    assert n["activity"] == {"page_id": p, "text": "추가: “추가”", "kind": "suggestion"}


async def test_notify_comment_author_only(client, cn):
    await as_user(client, EMAILS["u2"])
    _, cid = await add_thread(client, cn["B"], cn["space"], [["u2"]])
    await as_user(client, EMAILS["u3"])
    res = await call(client, "notifyComment", {"commentId": cid})
    assert res.status_code == 403 and res.json()["message"] == "내가 쓴 댓글만 알릴 수 있습니다."
    assert (await call(client, "notifyComment", {"commentId": "없음"})).status_code == 404
    await call(client, "signOut")
    client.cookies.clear()
    assert (await call(client, "notifyComment", {"commentId": cid})).status_code == 401
    assert (await call(client, "notifyReaction", {"commentId": cid})).status_code == 401


async def test_notify_reaction_rules(client, db, cn):
    s, u1, u2 = cn["space"], cn["u1"], cn["u2"]
    _, c1 = await add_thread(client, cn["B"], s, [["u1 댓글"]])
    await as_user(client, EMAILS["u2"])
    assert (await apply(client, tx(op("comment", c1, ["reactions"], "set", {"👍": [u2]}, space_id=s)))).status_code == 200
    assert (await call(client, "notifyReaction", {"commentId": c1, "emoji": "👍"})).json() == {"notified": 1}
    [n] = await notes(db, u1)
    assert n["activity"]["kind"] == "reaction" and n["activity"]["reaction"] == "👍"
    assert (await call(client, "notifyReaction", {"commentId": c1, "emoji": "🎉"})).json() == {"notified": 0}
    _, c2 = await add_thread(client, cn["B"], s, [["u2 댓글"]])
    assert (await call(client, "notifyReaction", {"commentId": c2, "emoji": "👍"})).json() == {"notified": 0}
