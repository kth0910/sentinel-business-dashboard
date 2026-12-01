"""허브의 접근 확인 콜백: 짧게 쓰는 DB 세션을 열어 권한 함수로 계산한다(원본 app.ts의 setAccess).

방송(records)은 클라이언트 한 명의 방송 한 번마다 세션 하나·Lookup 하나로 모든 레코드의 역할과 가리기를 계산한다
(레코드마다 세션을 열면 큰 CSV 가져오기 방송이 수십 초 걸렸다).
"""
from app.databases.propaccess import redact_database_record
from app.db import SessionLocal
from app.records.apply import Change
from app.records.permissions import Lookup, effective_role, is_space_member, record_role
from app.records.recordmap import UserVisibility, redact_space


class DbAccess:
    async def page(self, page_id: str, user_id: str) -> bool:
        async with SessionLocal() as db:
            return await effective_role(Lookup(db), page_id, user_id) != "none"

    async def space(self, space_id: str, user_id: str) -> bool:
        async with SessionLocal() as db:
            return is_space_member(await Lookup(db).space(space_id), user_id)

    async def records(self, changes: list[Change], user_id: str) -> list[dict]:
        """user_id에게 보낼 레코드 목록({"table","id","version","value","role"}, 역할 none은 뺀다)."""
        if not changes:
            return []
        out: list[dict] = []
        async with SessionLocal() as db:
            lookup = Lookup(db)
            users: UserVisibility | None = None
            for ch in changes:
                table, rec = ch.table, ch.record
                role = await record_role(lookup, table, rec, user_id)
                if role == "none":
                    continue
                if table == "space":
                    value = redact_space(rec, user_id)
                elif table in ("block", "collection"):
                    # 데이터베이스 속성 접근 규칙(행이나 collection이 아니면 받은 객체 그대로)
                    value = await redact_database_record(lookup, table, rec, user_id)
                elif table == "lit_user":
                    users = users or UserVisibility(lookup, user_id)
                    value = await users.user(rec)
                else:
                    value = rec
                out.append({"table": table, "id": rec.get("id"), "version": rec.get("version"), "value": value, "role": role})
        return out
