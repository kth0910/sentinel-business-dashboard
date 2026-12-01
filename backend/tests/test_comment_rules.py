"""댓글 쓰기 규칙(이미 있는 guard 규칙 고정)과 댓글 권한자의 제안 편집."""
import pytest

from app.records.serverwrite import ServerWrite
from app.records.store import get_record, new_id
from tests.comment_fixtures import add_thread, reply_ops, thread_ops
from tests.db_fixtures import add_permissions, dbws, set_fields  # noqa: F401
from tests.members_fixtures import as_user, call, hooks, mws  # noqa: F401
from tests.test_apply_changes import apply, op, tx


@pytest.fixture
async def cw(client, db, dbws):
    """u1 개인 페이지 P 아래 텍스트 블록 B. P에 u2 comment_only, u3 reader."""
    p, s, b = dbws["private"], dbws["space"], new_id()
    async with ServerWrite(db) as w:
        await w.save("block", {"id": b, "type": "text", "space_id": s, "alive": True, "parent_id": p,
                               "parent_table": "block", "properties": {"title": [["첫 줄"]]}, "created_by_id": dbws["u1"]})
    await add_permissions(db, p, {"type": "user_permission", "user_id": dbws["u2"], "role": "comment_only"},
                          {"type": "user_permission", "user_id": dbws["u3"], "role": "reader"})
    return {**dbws, "P": p, "B": b}


async def status(client, *ops) -> int:
    return (await apply(client, tx(*ops))).status_code


async def test_commenter_threads(client, db, cw):
    s = cw["space"]
    await as_user(client, "kim@example.com")
    ops, did, cid = thread_ops(cw["B"], s, [["의견"]])
    ops[0]["args"]["created_by_id"] = cw["u1"]
    assert await status(client, *ops) == 200
    assert (await get_record(db, "discussion", did))["created_by_id"] == cw["u2"]
    assert (await get_record(db, "comment", cid))["created_by_id"] == cw["u2"]
    rops, _ = reply_ops(did, s, [["답글"]])
    assert await status(client, *rops) == 200
    await as_user(client, "lee@example.com")
    assert await status(client, *thread_ops(cw["B"], s, [["안 됨"]])[0]) == 403


async def test_comment_author_only(client, cw):
    s = cw["space"]
    did, c1 = await add_thread(client, cw["B"], s, [["u1 댓글"]])
    await as_user(client, "kim@example.com")
    rops, c2 = reply_ops(did, s, [["u2 댓글"]])
    assert await status(client, *rops) == 200
    assert await status(client, op("comment", c1, ["text"], "set", [["고침"]], space_id=s)) == 403
    assert await status(client, op("comment", c2, [], "update", {"text": [["고침"]], "edited": True}, space_id=s)) == 200
    assert await status(client, op("comment", c1, ["alive"], "set", False, space_id=s)) == 403
    await as_user(client, "hong@example.com")
    assert await status(client, op("comment", c2, ["alive"], "set", False, space_id=s)) == 200


async def test_reactions_own_only(client, cw):
    s, u1, u2 = cw["space"], cw["u1"], cw["u2"]
    _, c1 = await add_thread(client, cw["B"], s, [["u1 댓글"]])
    assert await status(client, op("comment", c1, ["reactions"], "set", {"👍": [u1]}, space_id=s)) == 200
    await as_user(client, "kim@example.com")
    assert await status(client, op("comment", c1, ["reactions"], "set", {"👍": [u1, u2]}, space_id=s)) == 200
    assert await status(client, op("comment", c1, ["reactions"], "set", {"👍": [u2]}, space_id=s)) == 403


async def test_resolve_and_mute(client, cw):
    s, u1, u2 = cw["space"], cw["u1"], cw["u2"]
    did, _ = await add_thread(client, cw["B"], s, [["u1 토론"]])
    await as_user(client, "kim@example.com")
    assert await status(client, op("discussion", did, [], "update", {
        "resolved": True, "resolved_by_id": u2, "resolved_time": 1}, space_id=s)) == 200
    assert await status(client, op("discussion", did, ["muted_user_ids"], "set", [u2], space_id=s)) == 200
    assert await status(client, op("discussion", did, ["muted_user_ids"], "set", [u2, u1], space_id=s)) == 403
    assert await status(client, op("discussion", did, ["alive"], "set", False, space_id=s)) == 403
    own, _ = await add_thread(client, cw["B"], s, [["u2 토론"]])
    assert await status(client, op("discussion", own, ["alive"], "set", False, space_id=s)) == 200


def title(b: str, s: str, rt: list, **extra) -> dict:
    return op("block", b, [], "update", {"properties": {"title": rt}, **extra}, space_id=s)


async def test_commenter_suggests_only(client, db, cw):
    s, b, u1, u2 = cw["space"], cw["B"], cw["u1"], cw["u2"]
    await as_user(client, "kim@example.com")
    ops, did, _ = thread_ops(b, s, [["추가"]], dtype="suggestion", comment_extra={"suggestion": True})
    suggested = [["첫 줄"], ["추가", [["si", did]]]]
    assert await status(client, *ops, title(b, s, suggested, last_edited_by_id=u2, last_edited_time=5)) == 200
    assert (await get_record(db, "block", b))["properties"]["title"] == suggested
    assert await status(client, title(b, s, [["첫 줄!"]])) == 403
    assert await status(client, op("block", b, ["format"], "set", {"block_color": "red"}, space_id=s)) == 403
    assert await status(client, title(b, s, [["첫 줄추가"]])) == 403  # 자기 제안 수락
    assert await status(client, title(b, s, [["첫 줄"]])) == 200  # 자기 제안 거두기
    assert await status(client, title(b, s, [["첫 줄"], ["남", [["si", did]]]], last_edited_by_id=u1)) == 403
    # 페이지 블록에는 제안할 수 없다
    assert await status(client, title(cw["P"], s, [["제목"], ["x", [["si", did]]]])) == 403
    # u1(편집자)이 단 제안을 u2가 거둘 수 없다
    await as_user(client, "hong@example.com")
    ops1, did1, _ = thread_ops(b, s, [["남의"]], dtype="suggestion", comment_extra={"suggestion": True})
    assert await status(client, *ops1, title(b, s, [["첫 줄"], ["남의", [["si", did1]]]])) == 200
    assert await status(client, title(b, s, [["첫 줄"], ["남의", [["si", did1]]], ["!"]])) == 200  # 편집자는 무엇이든
    await as_user(client, "kim@example.com")
    assert await status(client, title(b, s, [["첫 줄"], ["!"]])) == 403
    # 잠긴 페이지에는 제안할 수 없다
    await set_fields(db, "block", cw["P"], format={"block_locked": True})
    ops2, did2, _ = thread_ops(b, s, [["잠김"]], dtype="suggestion", comment_extra={"suggestion": True})
    assert await status(client, *ops2, title(b, s, [["첫 줄"], ["남의", [["si", did1]]], ["!"], ["잠김", [["si", did2]]]])) == 403
