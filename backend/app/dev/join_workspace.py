from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.users import find_user_by_login
from app.config import get_settings
from app.records.permissions import WORKSPACE_ROLES
from app.records.seed import add_member, ensure_user_records
from app.records.serverwrite import ServerWrite
from app.records.store import get_record


async def join_workspace(db: AsyncSession, email: str, space_id: str, role: str, app_env: str) -> None:
    """개발용: 기존 사용자를 워크스페이스에 넣고 커밋한다. 정식 초대 기능이 아니다."""
    if app_env == "production":
        raise RuntimeError("운영 환경에서는 이 명령을 쓸 수 없습니다.")
    if role not in WORKSPACE_ROLES:
        raise ValueError(f"알 수 없는 역할입니다: {role}")
    user = await find_user_by_login(db, email, get_settings().company_email_domain)  # 사내 아이디 또는 이메일
    if user is None:
        raise ValueError(f"등록되지 않은 아이디 또는 이메일입니다: {email}")
    if await get_record(db, "space", space_id) is None:
        raise ValueError(f"워크스페이스를 찾을 수 없습니다: {space_id}")
    async with ServerWrite(db) as w:
        await ensure_user_records(db, user)
        await add_member(w, space_id, user.id, role)
