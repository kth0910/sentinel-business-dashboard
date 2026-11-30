"""서버가 만드는 쓰기의 통로: 원본 litpage-ref/apps/server/src의 서버 쪽 쓰기(client=False)를 옮긴 것.

`async with ServerWrite(db) as w:`에 들어가면 전역 쓰기 잠금을 잡고(applyChanges와 같은 잠금), 블록을 나갈 때
커밋한 뒤 커밋 뒤 훅(실시간 방송)을 부른다. 예외가 나면 롤백하고 훅은 부르지 않는다.
잠금을 잡은 뒤에 `get`으로 다시 읽고 판단해야 다른 쓰기와 어긋나지 않는다.
"""
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.records.apply import WRITE_LOCK_KEY, Change, run_commit_hooks
from app.records.permissions import Lookup
from app.records.recordmap import RecordMapBuilder
from app.records.store import get_record, put_record


class ServerWrite:
    def __init__(self, db: AsyncSession, origin_client_id: str | None = None):
        self.db = db
        self.origin_client_id = origin_client_id
        self.changes: list[Change] = []

    async def __aenter__(self) -> "ServerWrite":
        await self.db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": WRITE_LOCK_KEY})
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if exc_type is not None:
            await self.db.rollback()
            return
        try:
            await self.db.commit()
        except Exception:
            await self.db.rollback()
            raise
        await run_commit_hooks(self.changes, self.origin_client_id)

    async def get(self, table: str, id: str | None) -> dict | None:
        """잠금 뒤 DB의 최신 값(이번 쓰기에서 저장한 값 포함)."""
        if not id:
            return None
        return await get_record(self.db, table, id)

    async def save(self, table: str, rec: dict) -> dict:
        """version을 저장된 값 + 1(없으면 1)로 정해 저장하고 방송할 변경에 넣는다."""
        prev = await get_record(self.db, table, rec["id"])
        rec["version"] = (prev["version"] if prev else 0) + 1
        await put_record(self.db, table, rec)
        self._record(table, rec)
        return rec

    def publish(self, table: str, rec: dict) -> None:
        """저장하지 않고 방송에만 넣는다(버전 그대로)."""
        self._record(table, rec)

    def _record(self, table: str, rec: dict) -> None:
        space_id = rec.get("space_id") or (rec["id"] if table == "space" else None)
        # 같은 레코드를 여러 번 넣으면 마지막 값 하나만 남기고, 순서는 처음 넣은 자리를 지킨다
        for i, ch in enumerate(self.changes):
            if ch.table == table and ch.record["id"] == rec["id"]:
                self.changes[i] = Change(table, rec, space_id)
                return
        self.changes.append(Change(table, rec, space_id))

    async def record_map(self, user_id: str) -> dict:
        """이번 쓰기의 레코드를 그 사용자 권한으로 담은 레코드 맵(커밋 뒤에 부른다)."""
        rm = RecordMapBuilder(Lookup(self.db), user_id)
        for ch in self.changes:
            await rm.add(ch.table, ch.record)
        return rm.map
