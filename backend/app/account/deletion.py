"""워크스페이스 삭제(원본 workspace.ts deleteWorkspace)와 계정 삭제(원본 account.ts getAccountDeletionPreview·deleteAccount).

원본과 다른 점(계획 문서의 결정): 워크스페이스 삭제는 데이터를 영구히 지우고(app.account.purge), 서버 설정의
기본 워크스페이스(`DEFAULT_SPACE_ID`)는 지우지 않는다.
"""
from typing import Any

from app.account.common import require_user
from app.account.purge import purge_space
from app.config import get_settings
from app.files.purge import remove_disk_files
from app.members.common import detach_member, role_of
from app.records.serverwrite import ServerWrite
from app.rpc.errors import NotFoundError, PermissionDenied, ValidationError
from app.rpc.registry import RpcContext, rpc

SPACE_NOT_FOUND = "워크스페이스를 찾을 수 없습니다."
OWNERS_ONLY = "워크스페이스 소유자만 워크스페이스를 지울 수 있습니다."
NAME_MISMATCH = "워크스페이스 이름이 일치하지 않습니다."
DEFAULT_SPACE = "기본 워크스페이스는 지울 수 없습니다. 서버 설정 DEFAULT_SPACE_ID를 먼저 바꾸세요."


def is_default_space(space_id: str) -> bool:
    return bool(get_settings().default_space_id) and space_id == get_settings().default_space_id


async def delete_space(w: ServerWrite, space: dict) -> list[str]:
    """멤버를 모두 떼어 내고(원본 deleteWorkspace) 그 공간의 줄을 지운다. 디스크에서 지울 파일 ID를 돌려준다."""
    current = space
    members = [
        p["user_id"] for p in space.get("permissions") or []
        if isinstance(p, dict) and p.get("type") == "user_permission" and p.get("user_id")
    ]
    for uid in members:
        current = await detach_member(w, current, uid)
    return await purge_space(w.db, space["id"])


@rpc("deleteWorkspace")
async def delete_workspace(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    space_id = body.get("spaceId")
    confirm = body.get("confirmName")
    async with ServerWrite(ctx.db) as w:
        space = await w.get("space", space_id) if isinstance(space_id, str) and space_id else None
        if space is None:
            raise NotFoundError(SPACE_NOT_FOUND)
        if role_of(space, uid) != "owner":
            raise PermissionDenied(OWNERS_ONLY)
        if is_default_space(space["id"]):
            raise ValidationError(DEFAULT_SPACE)
        # 원본처럼 서버도 이름을 확인한다(앞뒤 공백 무시)
        if not isinstance(confirm, str) or confirm.strip() != str(space.get("name") or "").strip():
            raise ValidationError(NAME_MISMATCH)
        removed = await delete_space(w, space)
    remove_disk_files(removed)
    return {}
