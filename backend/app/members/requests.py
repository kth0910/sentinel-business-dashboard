"""멤버 추가 요청·승인 RPC(원본 api/modules/workspace.ts requestMembers, resolveMemberRequest).
요청은 space.settings.member_requests에 쌓이고, 관리자 받은 편지함 알림은 "댓글·알림" 계획에서 붙인다."""
from typing import Any

from app.members.common import load_space, parse_emails, require_admin, require_member, require_user, users_by_email
from app.members.workspace import invite_existing
from app.records.permissions import Lookup
from app.records.recordmap import RecordMapBuilder
from app.records.serverwrite import ServerWrite
from app.records.store import get_record, new_id, now_ms
from app.rpc.errors import NotFoundError, PermissionDenied, ValidationError
from app.rpc.registry import RpcContext, rpc


def _requests_of(space: dict) -> list[dict]:
    settings = space.get("settings")
    reqs = settings.get("member_requests") if isinstance(settings, dict) else None
    return [r for r in reqs if isinstance(r, dict)] if isinstance(reqs, list) else []


def _with_requests(space: dict, reqs: list[dict]) -> dict:
    settings = space.get("settings")
    return {**space, "settings": {**(settings if isinstance(settings, dict) else {}), "member_requests": reqs}}


@rpc("requestMembers")
async def request_members(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    async with ServerWrite(ctx.db, ctx.client_id) as w:
        space = await load_space(w.db, body.get("spaceId"))
        require_member(space, uid)
        if (space.get("settings") or {}).get("allow_member_requests") is False:
            raise PermissionDenied("워크스페이스 소유자가 멤버 추가 요청을 꺼 두었습니다.")
        emails = parse_emails(body.get("emails"))
        if not emails:
            raise ValidationError("이메일 주소를 하나 이상 입력하세요.")
        await users_by_email(w.db, emails)  # 등록된 계정만(계정을 만들지 않는다)
        req = {"id": new_id(), "emails": emails, "requested_by": uid, "created_time": now_ms()}
        await w.save("space", _with_requests(space, [*_requests_of(space), req]))
    return {"request": req, "recordMap": await w.record_map(uid)}


@rpc("resolveMemberRequest")
async def resolve_member_request(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    async with ServerWrite(ctx.db, ctx.client_id) as w:
        space = await load_space(w.db, body.get("spaceId"))
        require_admin(space, uid)
        request_id = body.get("requestId")
        req = next((r for r in _requests_of(space) if r.get("id") == request_id), None)
        if req is None:
            raise NotFoundError("요청을 찾을 수 없습니다.")
        user_ids: list[str] = []
        if body.get("approve"):
            # 실패하면 예외로 롤백되어 요청이 남는다
            user_ids = await invite_existing(w, space, uid, list(req.get("emails") or []), "editor")
        fresh = await w.get("space", space["id"]) or space
        await w.save("space", _with_requests(fresh, [r for r in _requests_of(fresh) if r.get("id") != request_id]))
    rm = RecordMapBuilder(Lookup(w.db), uid)
    for ch in w.changes:
        await rm.add(ch.table, ch.record)
    for user_id in user_ids:
        await rm.add("lit_user", await get_record(w.db, "lit_user", user_id), "reader")
    return {"userIds": user_ids, "recordMap": rm.map}
