"""댓글 테스트 도우미(수집 대상 아님): 화면 features/comments/comments.tsx와 같은 연산으로 토론·댓글을 쓴다."""
from app.records.store import new_id, now_ms
from tests.test_apply_changes import apply, op, tx


def mention(uid: str) -> list:
    return [["‣", [["u", uid]]]]


def _comment(cid: str, did: str, space_id: str, text: list, extra: dict | None = None) -> dict:
    t = now_ms()
    return op("comment", cid, [], "set", {
        "id": cid, "parent_id": did, "parent_table": "discussion", "text": text, "alive": True,
        "created_time": t, "last_edited_time": t, "space_id": space_id, **(extra or {}),
    }, space_id=space_id)


def thread_ops(block_id: str, space_id: str, text: list, *, did: str | None = None, cid: str | None = None,
               dtype: str | None = None, property_id: str | None = None,
               comment_extra: dict | None = None) -> tuple[list[dict], str, str]:
    """새 토론(첫 댓글 포함)과 블록 discussions에 붙이기. (ops, did, cid)"""
    did, cid = did or new_id(), cid or new_id()
    d = {"id": did, "parent_id": block_id, "parent_table": "block", "resolved": False, "alive": True,
         "comments": [cid], "space_id": space_id}
    if dtype:
        d["type"] = dtype
    if property_id:
        d["property_id"] = property_id
    ops = [
        op("discussion", did, [], "set", d, space_id=space_id),
        _comment(cid, did, space_id, text, comment_extra),
        op("block", block_id, ["discussions"], "listAfter", {"id": did}, space_id=space_id),
    ]
    return ops, did, cid


def reply_ops(did: str, space_id: str, text: list, *, cid: str | None = None) -> tuple[list[dict], str]:
    cid = cid or new_id()
    return [_comment(cid, did, space_id, text),
            op("discussion", did, ["comments"], "listAfter", {"id": cid}, space_id=space_id)], cid


async def add_thread(client, block_id, space_id, text, **kw) -> tuple[str, str]:
    ops, did, cid = thread_ops(block_id, space_id, text, **kw)
    res = await apply(client, tx(*ops))
    assert res.status_code == 200, res.text
    return did, cid
