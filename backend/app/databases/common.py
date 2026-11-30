"""데이터베이스 RPC가 함께 쓰는 도우미.

(Task 8이 `apply_as_user`·`record_map_of`를, Task 9가 `owned_collections_of`를 이 모듈에서 가져다 쓴다.)
"""
import logging

from sqlalchemy.ext.asyncio import AsyncSession

from app.records.apply import Change, TransactionError, apply_transactions
from app.records.permissions import Lookup
from app.records.recordmap import RecordMapBuilder
from app.records.store import children_of, new_id
from app.rpc.errors import PayloadTooLargeError, PermissionDenied, UnauthorizedError, ValidationError
from app.rpc.registry import RpcContext

logger = logging.getLogger(__name__)


def require_user(ctx: RpcContext) -> str:
    if not ctx.user_id:
        raise UnauthorizedError("로그인이 필요합니다.")
    return ctx.user_id


async def rows_of(db: AsyncSession, collection_id: str) -> list[dict]:
    """데이터베이스의 행(살아 있고 템플릿이 아닌 것)을 만든 시각, 같으면 ID 순으로."""
    rows = [
        b for b in await children_of(db, "block", collection_id)
        if b.get("parent_table") == "collection" and b.get("alive") and not b.get("is_template")
    ]
    rows.sort(key=lambda b: (b.get("created_time") or 0, b["id"]))
    return rows


async def owned_collections_of(lookup: Lookup, b: dict) -> list[dict]:
    """데이터베이스 블록이 가진 데이터 소스: 블록의 collection, 여러 데이터 소스 목록, 블록 아래 보기가 가리키는 것
    (원본 dbcopy.ts ownedCollectionsOf). 부모가 그 블록이고 살아 있는 것만."""
    ids: dict[str, None] = {}
    if isinstance(b.get("collection_id"), str) and b["collection_id"]:
        ids[b["collection_id"]] = None
    fmt = b.get("format") if isinstance(b.get("format"), dict) else {}
    pointers = fmt.get("collection_pointers")
    for p in pointers if isinstance(pointers, list) else []:
        if isinstance(p, dict) and isinstance(p.get("id"), str) and p["id"]:
            ids[p["id"]] = None
    for v in await children_of(lookup.db, "collection_view", b["id"]):
        vfmt = v.get("format") if isinstance(v.get("format"), dict) else {}
        pointer = vfmt.get("collection_pointer")
        pid = pointer.get("id") if isinstance(pointer, dict) else None
        if isinstance(pid, str) and pid:
            ids[pid] = None
    out: list[dict] = []
    for cid in ids:
        c = await lookup.collection(cid)
        if c and c.get("alive") is not False and c.get("parent_id") == b["id"]:
            out.append(c)
    return out


async def apply_as_user(ctx: RpcContext, user_id: str, space_id: str | None, ops: list[dict]) -> list[Change]:
    """사용자를 대신하는 서버 쓰기: 연산들을 트랜잭션 하나로 `apply_transactions`(guard 전체 검사)에 넘긴다.
    출처 없이 방송한다. 거절 사유는 서버 기록에만 남기고 화면에는 정해진 문구만 보낸다."""
    transaction = {"id": new_id(), "spaceId": space_id or "", "operations": ops}
    try:
        return await apply_transactions(ctx.db, user_id, [transaction], None)
    except TransactionError as e:
        logger.info("서버 쓰기 거절 (user=%s, status=%s): %s", user_id, e.status, e.message)
        if e.status == 403:
            raise PermissionDenied("이 작업을 할 권한이 없습니다.") from None
        if e.status == 413:
            raise PayloadTooLargeError("너무 커서 복제할 수 없습니다.") from None
        raise ValidationError("잘못된 요청입니다.") from None


async def record_map_of(db: AsyncSession, user_id: str, changes: list[Change]) -> dict:
    """바뀐 레코드들을 이 사람이 볼 수 있는 모양의 레코드 맵으로."""
    rm = RecordMapBuilder(Lookup(db), user_id)
    for ch in changes:
        await rm.add(ch.table, ch.record)
    return rm.map
