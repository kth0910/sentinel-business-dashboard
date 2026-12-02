"""페이지 검증과 소유자, 검증된 페이지 목록, 만료 알림: 원본 api/modules/wiki.ts.

  setPageVerification {pageId, verified, expiry}  검증(expiry ms까지 또는 null = 무기한) / 검증 지우기. 위키 페이지는
                         검증 속성(소유자 = 소유자 속성), 그 밖의 페이지는 format.page_verification(business 이상).
                         소유자가 있으면 소유자(또는 워크스페이스 관리자)만. 만료되면 소유자에게 받은 편지함 알림.
  setPageOwners {pageId, owners}                  데이터베이스가 아닌 페이지의 검증 소유자(검증된 동안은 한 명 이상).
  getVerifiedPages {spaceId, query?, ownerId?, status?, limit?}   설정 › 검증된 페이지.

검증 값은 서버만 쓴다: applyChanges로 온 연산은 guard가 막는다(app/records/verification.py).
"""
from typing import Any

from sqlalchemy import Text, cast, or_, select

from app.databases.common import apply_as_user, record_map_of, require_user
from app.notifications.notify import push_notification
from app.notifications.scheduler import Job, cancel_job, register_job_handler, schedule_job
from app.records.archive import is_archived
from app.records.permissions import Lookup, effective_role, is_space_admin, is_space_member
from app.records.recordmap import RecordMapBuilder
from app.records.richtext import to_plain_text
from app.records.serverwrite import ServerWrite
from app.records.store import now_ms, records
from app.records.verification import (
    encode_people,
    encode_verification_value,
    make_verification,
    read_verification,
    verification_prop_info,
)
from app.rpc.errors import PermissionDenied, ValidationError
from app.rpc.registry import RpcContext, rpc
from app.wiki.wiki import is_wiki_collection, page_or_raise

MAX_EXPIRY_MS = 10 * 365 * 86_400_000
MAX_OWNERS = 50
EXPIRY_JOB = "verification_expiry"
UPGRADE_MESSAGE = "요금제를 업그레이드해야 검증 설정을 바꿀 수 있습니다."
UNTITLED = "제목 없음"


def _business(space: dict | None) -> bool:
    return bool(space) and space.get("plan_type") in ("business", "enterprise")


def _job_key(page_id: str) -> str:
    return f"verification:{page_id}"


async def _row_collection(lookup: Lookup, page: dict) -> dict | None:
    return await lookup.collection(page.get("parent_id")) if page.get("parent_table") == "collection" else None


async def _title_of(lookup: Lookup, b: dict) -> str:
    if b.get("type") == "collection_view_page" and b.get("collection_id"):
        t = to_plain_text((await lookup.collection(b["collection_id"]) or {}).get("name"))
        if t:
            return t
    return to_plain_text((b.get("properties") or {}).get("title")) or UNTITLED


@rpc("setPageVerification")
async def set_page_verification(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    page = await page_or_raise(lookup, body.get("pageId"), uid, "read_and_write")
    if await is_archived(lookup, page["id"]):
        raise ValidationError("보관을 해제한 뒤에 검증할 수 있습니다.")
    space = await lookup.space(page.get("space_id"))
    col = await _row_collection(lookup, page)
    prop = verification_prop_info(col.get("schema")) if col else None
    if col and not prop:
        raise ValidationError("이 데이터베이스에는 검증 속성이 없습니다.")
    if page.get("type") != "page" and not prop:
        raise ValidationError("페이지만 검증할 수 있습니다.")
    # 위키는 모든 요금제, 그 밖의 페이지·데이터베이스는 business 이상
    if not is_wiki_collection(col) and not _business(space):
        raise PermissionDenied(UPGRADE_MESSAGE)
    info = read_verification(page, col)
    if info["owners"] and uid not in info["owners"] and not is_space_admin(space, uid):
        if prop and prop[1]:
            owner_name = ((col.get("schema") or {}).get(prop[1]) or {}).get("name") or "소유자"
            raise PermissionDenied(f"{owner_name}에 지정된 사람만 이 페이지를 검증할 수 있습니다.")
        raise PermissionDenied("페이지 소유자만 이 페이지를 검증할 수 있습니다.")
    now = now_ms()
    verified = bool(body.get("verified"))
    exp: int | None = None
    if verified and body.get("expiry") is not None:
        try:
            exp = int(float(body["expiry"]))
        except (TypeError, ValueError, OverflowError):
            exp = 0
        if exp <= now or exp > now + MAX_EXPIRY_MS:
            raise ValidationError("앞으로의 날짜를 고르세요.")
    sp = page.get("space_id")
    ptr = {"table": "block", "id": page["id"], "spaceId": sp}
    ops: list[dict] = []
    if prop:
        pid, owner_pid = prop
        value = make_verification(uid, now, exp) if verified else None
        ops.append({"pointer": ptr, "path": ["properties", pid], "command": "set", "args": encode_verification_value(value)})
        # 검증에는 소유자가 한 명 이상 있어야 한다: 없으면 검증한 사람이 소유자가 된다
        if verified and owner_pid and not info["owners"]:
            ops.append({"pointer": ptr, "path": ["properties", owner_pid], "command": "set", "args": encode_people([uid])})
    else:
        owners = info["owners"] or [uid]
        ops.append({"pointer": ptr, "path": ["format"], "command": "update",
                    "args": {"page_verification": make_verification(uid, now, exp, owners) if verified else None}})
    # 만료 알림 예약(쓰기와 같은 트랜잭션으로 커밋된다)
    if verified and exp:
        await schedule_job(ctx.db, EXPIRY_JOB, _job_key(page["id"]), exp, {"pageId": page["id"], "expiry": exp})
    else:
        await cancel_job(ctx.db, _job_key(page["id"]))
    changes = await apply_as_user(ctx, uid, sp, ops)
    return {"recordMap": await record_map_of(ctx.db, uid, changes)}


@rpc("setPageOwners")
async def set_page_owners(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    page = await page_or_raise(lookup, body.get("pageId"), uid, "read_and_write")
    if page.get("parent_table") == "collection":
        raise ValidationError("데이터베이스 페이지는 소유자 속성을 고치세요.")
    space = await lookup.space(page.get("space_id"))
    if not _business(space):
        raise PermissionDenied(UPGRADE_MESSAGE)
    raw = body.get("owners") if isinstance(body.get("owners"), list) else []
    owners = list(dict.fromkeys(x for x in raw if isinstance(x, str) and x))[:MAX_OWNERS]
    # 소유자는 페이지를 볼 수 있는 사람(워크스페이스 멤버나 초대된 게스트)
    for oid in owners:
        if not await lookup.get("lit_user", oid) or (
                not is_space_member(space, oid) and await effective_role(lookup, page["id"], oid) == "none"):
            raise ValidationError("소유자는 이 페이지에 접근할 수 있는 사람이어야 합니다.")
    info = read_verification(page)
    cur = (page.get("format") or {}).get("page_verification")
    cur = cur if isinstance(cur, dict) else None
    if info["status"] != "none" and not owners:
        raise ValidationError("검증을 켜려면 소유자를 한 명 이상 지정하세요.")
    if cur and info["owners"] and uid not in info["owners"] and not is_space_admin(space, uid):
        raise PermissionDenied("페이지 소유자만 소유자를 바꿀 수 있습니다.")
    nxt = {**cur, "owners": owners} if cur else {"state": "none", "owners": owners}
    changes = await apply_as_user(ctx, uid, page.get("space_id"), [{
        "pointer": {"table": "block", "id": page["id"], "spaceId": page.get("space_id")}, "path": ["format"],
        "command": "update", "args": {"page_verification": nxt}}])
    return {"recordMap": await record_map_of(ctx.db, uid, changes)}


@rpc("getVerifiedPages")
async def get_verified_pages(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    space = await lookup.space(body.get("spaceId") if isinstance(body.get("spaceId"), str) else None)
    if not space or not is_space_member(space, uid):
        raise PermissionDenied("이 워크스페이스의 멤버가 아닙니다.")
    q = str(body.get("query") or "").strip().lower()[:200]
    try:
        limit = int(body.get("limit") or 200)
    except (TypeError, ValueError):
        limit = 200
    limit = max(1, min(limit, 500))
    status = body.get("status") if isinstance(body.get("status"), str) else None
    owner_id = body.get("ownerId") if isinstance(body.get("ownerId"), str) else None
    text = cast(records.c.data, Text)
    found = (await ctx.db.execute(
        select(records.c.data).where(
            records.c.tbl == "block", records.c.space_id == space["id"], records.c.alive.is_(True),
            or_(text.like('%"page_verification"%'), text.like('%"vr"%')),
        ).limit(5000)
    )).scalars().all()
    rm = RecordMapBuilder(lookup, uid)
    out: list[dict] = []
    now = now_ms()
    for b in found:
        if await effective_role(lookup, b["id"], uid) == "none":
            continue
        col = await _row_collection(lookup, b)
        info = read_verification(b, col, now)
        if info["status"] == "none" or (status and status != info["status"]):
            continue
        if owner_id and owner_id not in info["owners"]:
            continue
        title = await _title_of(lookup, b)
        if q and q not in title.lower():
            continue
        await rm.add("block", b)
        if col:
            await rm.add("collection", col)
        for person in dict.fromkeys([*info["owners"], info["verifiedBy"]]):
            if person:
                await rm.add("lit_user", await lookup.get("lit_user", person), "reader")
        out.append({"pageId": b["id"], "title": title, "status": info["status"], "verifiedBy": info["verifiedBy"],
                    "verifiedTime": info["verifiedTime"], "expiryTime": info["expiryTime"], "owners": info["owners"],
                    "wiki": is_wiki_collection(col)})
        if len(out) >= limit:
            break
    out.sort(key=lambda p: -(p["verifiedTime"] or 0))
    return {"pages": out, "recordMap": rm.map}


async def fire_verification_expiry(db, payload: Any, job: Job | None = None) -> int:
    """검증이 만료되면 소유자(없으면 검증한 사람)에게 받은 편지함 알림. 그사이 다시 검증했거나 지웠으면 보내지 않는다."""
    if not isinstance(payload, dict) or not isinstance(payload.get("pageId"), str):
        return 0
    lookup = Lookup(db)
    page = await lookup.block(payload["pageId"])
    if not page or not page.get("alive"):
        return 0
    col = await _row_collection(lookup, page)
    info = read_verification(page, col)
    if info["status"] != "expired" or info["expiryTime"] != payload.get("expiry"):
        return 0
    recipients = info["owners"] or ([info["verifiedBy"]] if info["verifiedBy"] else [])
    n = 0
    async with ServerWrite(db) as w:
        for user_id in dict.fromkeys(recipients):
            if await effective_role(lookup, page["id"], user_id) == "none":
                continue
            await push_notification(
                w, user_id=user_id, space_id=page.get("space_id"), type="verification_expired",
                navigable_block_id=page["id"], actor_id=info["verifiedBy"],
                activity={"kind": "wiki" if is_wiki_collection(col) else "page", "expiry_time": info["expiryTime"],
                          "verified_time": info["verifiedTime"], "verified_by": info["verifiedBy"]},
            )
            n += 1
    return n


register_job_handler(EXPIRY_JOB, fire_verification_expiry)
