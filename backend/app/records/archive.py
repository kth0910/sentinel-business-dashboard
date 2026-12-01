"""페이지 보관 상태: 원본 packages/shared/src/archive.ts.

보관 표시는 보관한 페이지 자신(`archived_time`·`archived_by`)에 있고, 그 아래는 그 조상 때문에 보관된 것으로 본다.
팀스페이스를 보관하면(`archived_by`) 그 팀의 페이지도 보관된 것으로 본다.
"""
from app.records.permissions import Lookup

MAX_ARCHIVE_WALK = 200


def is_archived_record(b: dict | None) -> bool:
    """원본 isArchivedRecord: 레코드 자신에 보관 표시가 있다."""
    t = (b or {}).get("archived_time")
    return isinstance(t, (int, float)) and not isinstance(t, bool) and t > 0


async def archive_state_of(lookup: Lookup, block_id: str | None) -> dict | None:
    """원본 archiveStateOf: {"root": 보관한 블록, "direct": 자신인가} 또는 {"team": 팀, "direct": False}, 아니면 None."""
    cur = await lookup.block(block_id)
    start = cur
    for _ in range(MAX_ARCHIVE_WALK):
        if not cur:
            return None
        if is_archived_record(cur):
            return {"root": cur, "direct": cur is start}
        table = cur.get("parent_table")
        if table == "block":
            cur = await lookup.block(cur.get("parent_id"))
        elif table == "collection":
            col = await lookup.collection(cur.get("parent_id"))
            cur = await lookup.block(col.get("parent_id")) if col else None
        elif table == "team":
            team = await lookup.team(cur.get("parent_id"))
            return {"team": team, "direct": False} if team and team.get("archived_by") else None
        else:
            return None
    return None


async def is_archived(lookup: Lookup, block_id: str | None) -> bool:
    return await archive_state_of(lookup, block_id) is not None
