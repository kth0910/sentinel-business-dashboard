"""데이터베이스 규칙을 역할 계산에 넣는다: 원본 shared/database/access.ts의 databaseRoleExtension·hasCreatePermission,
server/propaccess.ts의 someRowReachable·collectionRole을 옮긴 것.

permissions.effective_role·record_role이 함수 안에서 불러 쓴다(순환 import를 피하려고 이쪽은 permissions를 위쪽에서 import).
이 모듈의 계산 결과 기억은 모두 `lookup.memo`에 둔다(한 요청 안에서만 산다).
"""
import re

from sqlalchemy import Text, and_, cast, func, or_, select

from app.databases.rules import (
    create_permission_of,
    is_database_block,
    page_access_rules_of,
    row_rule_role,
)
from app.records.permissions import RANK, Lookup, effective_role, is_space_member, max_role, role_at_least
from app.records.store import records

def rank_of(role: str) -> float:
    return RANK.get(role, 0) if isinstance(role, str) else 0


MAX_CHAIN = 500       # 데이터베이스 행에서 위로 따라가는 최대 단계(원본과 같음)
MAX_REACH_ROWS = 200  # 접근할 수 있는 행이 있는지 볼 때 확인하는 후보 행 수
_USER_ID = re.compile(r"^[\w-]{1,64}$")


async def has_create_permission(lookup: Lookup, db_block: dict | None, user_id: str | None) -> bool:
    """원본 hasCreatePermission: "만들기만 가능" 항목(본인 또는 워크스페이스 전체)이 있나."""
    if not db_block or not user_id:
        return False
    space = await lookup.space(db_block.get("space_id"))
    return create_permission_of(db_block, user_id, is_space_member(space, user_id)) is not None


async def database_role_extension(lookup: Lookup, block_id: str, user_id: str | None, role: str) -> str:
    """원본 databaseRoleExtension: 블록에서 위로 올라가며 지나는 데이터베이스의 규칙으로 역할을 올린다(낮추지 않는다).

    - 데이터베이스 행 안: 그 데이터베이스의 페이지 단위 접근 규칙이 주는 역할. 데이터베이스의 "내용 편집 가능"은
      행과 그 안의 내용에서는 "편집 가능"(read_and_write)이 된다.
    - 데이터베이스 블록 자체: "만들기만 가능" 사람은 데이터베이스(보기·스키마)를 보되 행은 못 본다(reader).
    """
    if not user_id:
        return role
    start = await lookup.block(block_id)
    if not start:
        return role
    out = role
    in_row = False
    cur: dict | None = start
    for _ in range(MAX_CHAIN):
        if not cur:
            break
        if cur.get("parent_table") == "collection":
            col = await lookup.collection(cur.get("parent_id"))
            if not col:
                break
            in_row = True
            rules = col.get("permission_rules")
            if isinstance(rules, list) and rules:
                # 규칙으로는 editor보다 높은 역할(owner 등)을 얻지 못한다
                rule = row_rule_role(cur, col, user_id)
                out = max_role(out, "editor" if rank_of(rule) > rank_of("editor") else rule)
            cur = await lookup.block(col.get("parent_id"))
            continue
        if cur.get("parent_table") != "block":
            break
        cur = await lookup.block(cur.get("parent_id"))
    if in_row and out == "content_only_editor":
        out = "read_and_write"
    if not role_at_least(out, "reader") and is_database_block(start) and await has_create_permission(lookup, start, user_id):
        out = "reader"
    return out


async def some_row_reachable(lookup: Lookup, c: dict, user_id: str | None) -> bool:
    """원본 someRowReachable: 데이터베이스에 접근할 수 없어도 이 사람이 열 수 있는 행이 하나라도 있나
    (행에 직접 공유된 경우, 페이지 단위 규칙이 그 사람을 가리키는 경우)."""
    key = ("reach", c.get("id"), user_id)
    if key in lookup.memo:
        return lookup.memo[key]
    shared = and_(
        func.jsonb_typeof(records.c.data["permissions"]) == "array",
        func.jsonb_array_length(records.c.data["permissions"]) > 0,
    )
    cond = shared
    if page_access_rules_of(c) and user_id and _USER_ID.fullmatch(user_id):
        cond = or_(shared, cast(records.c.data, Text).like(f'%"{user_id}"%'))
    res = await lookup.db.execute(
        select(records.c.id)
        .where(records.c.tbl == "block", records.c.parent_id == c.get("id"), records.c.alive.is_(True), cond)
        .limit(MAX_REACH_ROWS)
    )
    ok = False
    for row_id in res.scalars().all():
        if await effective_role(lookup, row_id, user_id) != "none":
            ok = True
            break
    lookup.memo[key] = ok
    return ok


async def collection_role(lookup: Lookup, c: dict | None, user_id: str | None) -> str:
    """원본 collectionRole: 데이터베이스 블록에 대한 역할. 블록은 못 열어도 열 수 있는 행이 있는 사람은 reader."""
    if not c or not c.get("parent_id"):
        return "none"
    parent = c["parent_id"]
    role = await effective_role(lookup, parent, user_id) if isinstance(parent, str) else "none"
    if role != "none":
        return role
    return "reader" if await some_row_reachable(lookup, c, user_id) else "none"
