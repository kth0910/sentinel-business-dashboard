"""데이터베이스 쓰기 규칙(1): 원본 litpage-ref/apps/server/src/dbaccess.ts의 잠금·내용 편집·만들기 권한·페이지 단위
접근 규칙 변경 부분. guard.TxGuard가 기존 레코드 수정(_decide)과 행 추가(_parent_problem)에서 부른다.

  - 데이터베이스 잠금(format.block_locked): 보기·스키마·데이터베이스 블록 구조를 못 바꾼다(잠금 토글·공유·댓글 제외).
    행은 그대로 편집할 수 있고, "새 페이지"는 보기의 수동 순서(page_sort) 끝에 붙일 수 있다.
  - 내용 편집 가능(content_only_editor)과 "페이지도 만들 수 있음"(만들기 권한): 데이터베이스 블록은 못 고쳐도 행을 더한다.
    내용 편집자는 page_sort도 고친다.
  - 페이지 단위 접근 규칙(collection.permission_rules): 전체 권한(editor)만 바꾼다.

guard를 import하지 않는다(순환 방지): 형 표시는 TYPE_CHECKING, 값 비교는 자체 `_same`.
결정값: 사유 문자열은 거절, None은 허락, UNDECIDED는 의견 없음(guard가 기존 표 규칙을 계속 본다).
옮기지 않은 것(다음 Task): 행 속성 값 검사, 스키마·속성 접근 규칙, 하위 항목, 스프린트 자동화, 생성 레코드 검사.
"""
import json
from typing import TYPE_CHECKING, Any

from app.databases.access import has_create_permission
from app.databases.rules import can_edit_database_content, is_database_block, is_database_locked
from app.records.permissions import role_at_least

if TYPE_CHECKING:
    from app.records.guard import TxGuard

LOCKED_MESSAGE = "This database is locked. Unlock it to change its views and properties."

# "의견 없음"(원본의 undefined)
UNDECIDED: Any = object()

# 잠긴 데이터베이스 블록에서도 바꿀 수 있는 format 키(잠금 자체)
_LOCK_KEYS = frozenset({"block_locked", "block_locked_by"})
# 데이터베이스 블록에서 "구조"로 치지 않는 키(공유, 댓글, 기록)
_FREE_BLOCK_KEYS = frozenset({
    "permissions", "discussions", "last_edited_time", "last_edited_by_id", "last_edited_by_table", "parent_id",
    "parent_table", "moved",
})


def _same(a: Any, b: Any) -> bool:
    return json.dumps(a, sort_keys=True, separators=(",", ":")) == json.dumps(b, sort_keys=True, separators=(",", ":"))


def _format_changed_beyond_lock(before: Any, after: Any) -> bool:
    b = before if isinstance(before, dict) else {}
    a = after if isinstance(after, dict) else {}
    return any(k not in _LOCK_KEYS and not _same(b.get(k), a.get(k)) for k in {*b.keys(), *a.keys()})


def _only_appends_created_rows(g: "TxGuard", before: Any, after: Any) -> bool:
    prev = before if isinstance(before, list) else []
    nxt = after if isinstance(after, list) else []
    kept = [i for i in nxt if not (isinstance(i, str) and f"block:{i}" in g.created and i not in prev)]
    return len(kept) == len(prev) and all(i == prev[n] for n, i in enumerate(kept))


async def can_add_database_rows(g: "TxGuard", c: dict) -> bool:
    """새 행(또는 옮겨 들어오는 행): 이번 호출에서 만든 collection이거나, 내용 편집 가능 이상이거나, 호스트 블록에 만들기 권한."""
    if f"collection:{c.get('id')}" in g.created:
        return True
    if can_edit_database_content(await g.role(c.get("parent_id"))):
        return True
    return await has_create_permission(g.lookup, await g.get("block", c.get("parent_id")), g.user_id)


async def database_update_decision(g: "TxGuard", table: str, before: dict, after: dict, keys: set[str]) -> Any:
    """기존 collection·collection_view·데이터베이스 블록 수정에 대한 결정(모듈 설명 참고)."""
    if table == "collection":
        host = await g.get("block", before.get("parent_id"))
        # 페이지 단위 접근 규칙은 공유와 같다: 전체 권한만, 잠겨 있어도 된다
        if "permission_rules" in keys and not role_at_least(await g.role(before.get("parent_id")), "editor"):
            return "Only people with full access can change page-level access"
        sharing_only = all(k == "permission_rules" for k in keys)
        if not sharing_only and is_database_locked(host) and f"block:{(host or {}).get('id')}" not in g.created:
            return LOCKED_MESSAGE
        return UNDECIDED
    if table == "collection_view":
        host = await g.get("block", before.get("parent_id"))
        if all(k == "page_sort" for k in keys):
            # 손으로 정한 행 순서는 데이터 입력이다: 내용 편집자, 그리고 잠겨 있어도
            if can_edit_database_content(await g.role(before.get("parent_id"))):
                return None
            col = await g.get("collection", (host or {}).get("collection_id")) if host else None
            if col and await can_add_database_rows(g, col) and _only_appends_created_rows(
                g, before.get("page_sort"), after.get("page_sort"),
            ):
                return None
            return UNDECIDED
        if is_database_locked(host):
            return LOCKED_MESSAGE
        return UNDECIDED
    if table == "block" and is_database_block(before) and is_database_locked(before):
        for k in keys:
            if k in _FREE_BLOCK_KEYS:
                continue
            if k == "format":
                if _format_changed_beyond_lock(before.get("format"), after.get("format")):
                    return LOCKED_MESSAGE
                continue
            if k == "alive":
                return "Unlock this database before moving it to Trash."
            return LOCKED_MESSAGE
    return UNDECIDED
