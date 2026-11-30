"""허브의 접근 확인 콜백: 호출마다 짧게 쓰는 DB 세션을 새로 열어 권한 함수로 계산한다(원본 app.ts의 setAccess)."""
from app.db import SessionLocal
from app.records.permissions import Lookup, effective_role, is_space_member, record_role
from app.records.recordmap import UserVisibility, redact_space


class DbAccess:
    async def page(self, page_id: str, user_id: str) -> bool:
        async with SessionLocal() as db:
            return await effective_role(Lookup(db), page_id, user_id) != "none"

    async def space(self, space_id: str, user_id: str) -> bool:
        async with SessionLocal() as db:
            return is_space_member(await Lookup(db).space(space_id), user_id)

    async def role(self, table: str, rec: dict, user_id: str) -> str:
        async with SessionLocal() as db:
            return await record_role(Lookup(db), table, rec, user_id)

    async def view(self, table: str, rec: dict, user_id: str) -> dict:
        if table == "space":
            return redact_space(rec, user_id)  # DB를 열지 않는다
        if table in ("block", "collection"):
            # 데이터베이스 속성 접근 규칙: 행이나 collection이 아니면 DB를 열지 않는다
            if table == "block" and (rec.get("parent_table") != "collection" or not isinstance(rec.get("properties"), dict)):
                return rec
            from app.databases.propaccess import redact_database_record

            async with SessionLocal() as db:
                return await redact_database_record(Lookup(db), table, rec, user_id)
        if table != "lit_user":
            return rec
        async with SessionLocal() as db:
            return await UserVisibility(Lookup(db), user_id).user(rec)
