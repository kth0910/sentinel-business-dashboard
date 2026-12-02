"""클라이언트 편집 트랜잭션 적용: 원본 litpage-ref/apps/server/src/records.ts의 applyTransactions를 옮긴 것.

한 호출의 모든 연산을 하나의 DB 트랜잭션 안에서 적용한다. 전역 쓰기 잠금(pg_advisory_xact_lock)을 먼저 잡고
(원본 SQLite의 BEGIN IMMEDIATE와 같은 효과), 연산마다 권한을 검사한 뒤(guard.TxGuard) 끝에 한꺼번에 저장한다.
하나라도 거절되면 롤백해 아무것도 남지 않는다.

저장 직전 단계(원본 onBeforePersist): 팀 사이드바 맞추기 → 복제 표시가 붙은 데이터 소스의 행 복사 → 행 기본값.
저장 직전에 같은 트랜잭션에서 페이지 기록(버전·활동, app.history.record)을 남기고, 저장 뒤 검색 색인을 한 번에
묶어 고치고 파일 참조를 쌓는다(app.search.index, app.files.refs).
새 파일 참조는 그 파일을 지금 읽을 수 있는 사람만 만들 수 있다(아니면 PermissionDenied로 전체 롤백).
옮기지 않은 것: 서버가 만드는 쓰기(client=False).
"""
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.databases.copy import copy_marked_sources
from app.databases.rowdefaults import apply_row_defaults
from app.files.refs import note_refs
from app.history.record import note_history
from app.records.guard import TxGuard, bad_string, record_shape_problem, strip_server_owned, validate_op
from app.records.ops import apply_operation
from app.records.pages import PAGE_TYPES
from app.records.permissions import Lookup
from app.records.teamsync import team_sidebar_changes
from app.records.store import applied_tx, get_record, now_ms, put_record
from app.search.index import index_blocks

logger = logging.getLogger(__name__)

# 전역 쓰기 잠금 번호(applyChanges끼리 한 번에 하나씩)
WRITE_LOCK_KEY = 7262001
MAX_TX_ID = 100
APPLIED_TX_TTL_MS = 2 * 86400_000
PRUNE_EVERY_MS = 3600_000
# space_id를 붙이지 않는 레코드(공간에 속하지 않음)
_NO_SPACE = ("space", "lit_user", "user_root", "user_settings")


@dataclass
class Change:
    table: str
    record: dict
    space_id: str | None


class TransactionError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


CommitHook = Callable[[list[Change], str | None], Awaitable[None]]
_commit_hooks: list[CommitHook] = []
_last_prune = 0


def on_commit(fn: CommitHook) -> None:
    """커밋에 성공한 applyChanges마다 (바뀐 레코드들, 보낸 클라이언트 ID)로 부를 함수를 등록한다(실시간 방송 등).
    훅이 실패해도 기록만 하고 쓰기를 되돌리거나 요청을 실패시키지 않는다."""
    _commit_hooks.append(fn)


async def run_commit_hooks(changes: list[Change], origin_client_id: str | None) -> None:
    """등록된 커밋 뒤 훅을 차례로 부른다. 훅이 실패해도 기록만 한다."""
    for fn in _commit_hooks:
        try:
            await fn(changes, origin_client_id)
        except Exception:
            logger.exception("applyChanges 커밋 뒤 훅이 실패했습니다")


def _validate(transactions: Any) -> None:
    """레코드를 건드리기 전에 모양부터 검사한다(위험한 경로, 모르는 테이블·명령 …)."""
    if not isinstance(transactions, list):
        raise TransactionError("Invalid transactions")
    for t in transactions:
        if not isinstance(t, dict) or not isinstance(t.get("operations"), list):
            raise TransactionError("Invalid transaction")
        if "id" in t and (not isinstance(t["id"], str) or len(t["id"]) > MAX_TX_ID or bad_string(t["id"])):
            raise TransactionError("Invalid transaction id")
        for op in t["operations"]:
            problem = validate_op(op)
            if problem:
                raise TransactionError(problem)
            strip_server_owned(op)


async def _tx_seen(db: AsyncSession, tx_id: str) -> bool:
    return (await db.execute(select(applied_tx.c.id).where(applied_tx.c.id == tx_id))).first() is not None


def _stamp_trash_time(prev: dict, rec: dict, now: int) -> None:
    """휴지통에 들어간 시각(`deleted_time`)은 서버가 정한다: 휴지통 자동 비우기(app.history.trash_retention)가 이 값으로
    30일을 센다. 페이지가 휴지통에 들어가는 순간(이전 값이 휴지통에 든 페이지가 아님: 살아 있었거나, 휴지통에 든 다른
    종류 블록이 페이지로 바뀜) 서버 시각으로 덮어쓰고, 이미 휴지통에 있던 페이지는 이전 값을 지킨다(화면이 보낸 옛 시각으로
    자동 영구 삭제를 앞당기지 못하게)."""
    if rec.get("alive") is not False or rec.get("type") not in PAGE_TYPES:
        return
    if prev.get("alive") is not False or prev.get("type") not in PAGE_TYPES:
        rec["deleted_time"] = now
    elif "deleted_time" in prev:
        rec["deleted_time"] = prev["deleted_time"]
    else:
        rec.pop("deleted_time", None)


async def _apply_locked(db: AsyncSession, user_id: str, transactions: list[dict]) -> tuple[list[Change], list[Change]]:
    """잠금을 잡은 트랜잭션 안에서 적용한다. (저장한 변경, 이미 적용돼 현재 값만 돌려줄 레코드)."""
    global _last_prune
    lookup = Lookup(db)
    changed: dict[str, Change] = {}
    tx_ids_by_key: dict[str, list[str]] = {}
    replayed: dict[str, Change] = {}  # 이미 적용된(재시도한) 트랜잭션이 가리키는 레코드
    guard = TxGuard(lookup, user_id, changed)

    for t in transactions:
        tx_id = t.get("id") or None
        if tx_id and await _tx_seen(db, tx_id):
            # 같은 요청의 재시도: 클라이언트가 대기 중인 연산을 정리하도록 현재 값을 알려 준다
            for op in t["operations"]:
                table, rid = op["pointer"]["table"], op["pointer"]["id"]
                rec = await get_record(db, table, rid)
                if rec:
                    replayed[f"{table}:{rid}"] = Change(table, rec, rec.get("space_id"))
            continue
        for op in t["operations"]:
            table, rid = op["pointer"]["table"], op["pointer"]["id"]
            key = f"{table}:{rid}"
            if tx_id:
                tx_ids_by_key[key] = [*(x for x in tx_ids_by_key.get(key, []) if x != tx_id), tx_id]
            before = changed[key].record if key in changed else await lookup.get(table, rid)
            try:
                after = apply_operation(before, op)
            except (ValueError, TypeError, KeyError, IndexError, AttributeError) as e:
                # 연산 오류(OperationError는 ValueError)나 저장된 값이 잘못된 모양이라 적용할 수 없는 연산
                raise TransactionError(f"Cannot apply {op['command']} on {key}: {e!r}") from None
            if after is None:
                continue
            denied = await guard.check_op(op, before, after)
            if denied:
                raise TransactionError(f"Permission denied for {op['command']} on {key}: {denied}", 403)
            space_id = after.get("space_id")
            if space_id is None:
                space_id = after["id"] if table == "space" else op["pointer"].get("spaceId")
            if table not in _NO_SPACE and space_id and after.get("space_id") is None:
                after["space_id"] = space_id
            changed[key] = Change(table, after, space_id)
            # 이후 권한 계산(부모 따라가기 등)이 호출 안의 값을 보게 한다
            lookup.override(table, after)

    denied = await guard.finalize()
    if denied:
        raise TransactionError(f"Permission denied: {denied}", 403)
    # 다른 사람을 팀에 더하거나 뺀 호출이면 그 사람들의 사이드바도 맞춘다(이미 바뀐 space_view가 있으면 그 값을 기준으로)
    for ch in await team_sidebar_changes(lookup, user_id, changed, guard.stored):
        changed[f"space_view:{ch.record['id']}"] = ch
    # 위키 홈에 새로 만든 페이지는 위키 페이지(행)가 된다(행 기본값보다 먼저). 순환 import를 피해 함수 안에서 불러온다
    from app.wiki.wiki import adopt_wiki_pages

    await adopt_wiki_pages(lookup, guard, user_id, changed)
    # 화면이 복제한 데이터 소스(nc_copy)에 원본의 행·템플릿을 더한다. 번호 매기기 전이라 복사된 행도 새 고유 ID를 받는다
    await copy_marked_sources(lookup, user_id, changed)
    # 서버가 정하는 행 값(고유 ID 번호·만든 사람 기본값·지운 제한 속성 값 정리)
    await apply_row_defaults(db, user_id, changed)
    # 데이터베이스 활동 알림(사람 속성 지정·행 구독): 같은 트랜잭션이라 거절된 호출은 알림을 남기지 않는다.
    # 행 기본값 뒤라서 "만든 사람" 기본값으로 들어간 본인은 받지 않는다. (순환 import를 피해 함수 안에서 불러온다)
    from app.notifications.activity import activity_notifications

    for ch in await activity_notifications(lookup, user_id, changed, guard.stored):
        changed[f"notification:{ch.record['id']}"] = ch
    # 리마인더 예약 맞추기(같은 트랜잭션이라 거절된 호출은 아무것도 예약하지 않는다)
    from app.notifications.reminders import sync_reminders

    await sync_reminders(lookup, db, user_id, changed, guard.stored)
    # 데이터베이스 자동화 감지 창 예약(자동화 자신이 쓴 변경은 건너뛴다)
    from app.automations.engine import note_automation_events

    await note_automation_events(lookup, db, user_id, changed, guard.stored)
    for key, ch in changed.items():
        problem = record_shape_problem(ch.table, ch.record)
        if problem:
            raise TransactionError(f"Cannot store {key}: {problem}")
    # 페이지 기록: 저장 전(DB가 이번 쓰기 전 상태)에 버전과 활동을 남긴다. 실패해도 편집은 저장된다(SAVEPOINT)
    await note_history(db, lookup, user_id, changed)

    now = now_ms()
    for t in transactions:
        if t.get("id"):
            await db.execute(insert(applied_tx).values(id=t["id"], at=now).on_conflict_do_nothing())
    if now - _last_prune > PRUNE_EVERY_MS:
        _last_prune = now
        await db.execute(delete(applied_tx).where(applied_tx.c.at < now - APPLIED_TX_TTL_MS))
    for key, ch in changed.items():
        prev = await get_record(db, ch.table, ch.record["id"]) or {}
        if ch.table == "block":
            _stamp_trash_time(prev, ch.record, now)
        ch.record["version"] = (prev.get("version") or 0) + 1
        # 서버 관리: 이 레코드에 마지막으로 적용된 트랜잭션들(클라이언트가 같은 대기 연산을 지운다)
        prev_ids = [x for x in prev.get("applied_tx_ids") or [] if isinstance(x, str)]
        ch.record["applied_tx_ids"] = [*prev_ids, *tx_ids_by_key.get(key, [])][-8:]
        await put_record(db, ch.table, ch.record, index=False)
    # 블록 수만큼 SQL이 늘지 않게 지우기·넣기를 묶어서 한다(커밋 전, 같은 트랜잭션)
    await index_blocks(db, [ch.record for ch in changed.values() if ch.table == "block"])
    # 파일 참조도 같은 자리에서 묶어 쌓는다. 새로 생기는 참조의 파일은 이 사람이 지금 읽을 수 있어야 한다
    # (권한을 잃은 사람이 예전 주소를 붙여 넣어 접근을 되찾지 못하게). 거절되면 호출 전체가 롤백된다
    await note_refs(db, [(ch.table, ch.record) for ch in changed.values()], check_user=user_id, lookup=lookup)
    return list(changed.values()), [ch for key, ch in replayed.items() if key not in changed]


async def apply_transactions(
    db: AsyncSession, user_id: str, transactions: list[dict], origin_client_id: str | None,
) -> list[Change]:
    """클라이언트 트랜잭션을 원자적으로 적용하고 커밋한다. 거절되면 TransactionError(400 또는 403)."""
    _validate(transactions)
    try:
        await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": WRITE_LOCK_KEY})
        out, replayed = await _apply_locked(db, user_id, transactions)
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    await run_commit_hooks(out, origin_client_id)
    return [*out, *replayed]
