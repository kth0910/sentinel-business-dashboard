"""사람 디렉터리·프로필·사람 검색 RPC(원본 api/modules/people.ts).

같은 워크스페이스 멤버만 디렉터리를 본다. 이메일은 `UserVisibility`를 따르고, 검색도 보는 사람에게 보이는 이름·이메일에만 맞춘다.
소유자는 `space.settings.people_profiles_enabled`·`hover_cards_enabled`·`people_activity_enabled`로 기능을 끌 수 있다.
"""
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.members.common import member_ids, require_user
from app.records.permissions import Lookup, effective_role, is_space_admin, is_space_member, team_visible_to
from app.records.recordmap import RecordMapBuilder, UserVisibility
from app.records.store import records, records_in_space
from app.rpc.errors import NotFoundError
from app.rpc.registry import RpcContext, rpc

ROLE_ORDER = {"owner": 0, "membership_admin": 1, "member": 2, "guest": 3, "none": 4}
PAGE_TYPES = ("page", "collection_view_page")


def _setting(space: dict, key: str) -> bool:
    s = space.get("settings")
    return not (isinstance(s, dict) and s.get(key) is False)


def _valid_tz(tz: Any) -> bool:
    if not isinstance(tz, str) or not tz:
        return False
    try:
        ZoneInfo(tz)
        return True
    except Exception:
        return False


def effective_time_zone(settings: dict, default: str = "UTC") -> str:
    """사용자 설정의 실제 시간대(원본 notify.ts effectiveTimeZone). 설정이 없으면 default."""
    s = settings if isinstance(settings, dict) else {}
    if s.get("time_zone_auto") is False and _valid_tz(s.get("time_zone")):
        return s["time_zone"]
    if _valid_tz(s.get("device_time_zone")):
        return s["device_time_zone"]
    if _valid_tz(s.get("time_zone")):
        return s["time_zone"]
    return default


async def role_in(db: AsyncSession, space: dict, user_id: str) -> str:
    """이 공간에서의 사람 역할: owner, membership_admin, member, guest(페이지에만 공유받음), none."""
    for p in space.get("permissions") or []:
        if isinstance(p, dict) and p.get("type") == "user_permission" and p.get("user_id") == user_id and p.get("role") != "none":
            return p.get("role") if p.get("role") in ("owner", "membership_admin") else "member"
    row = await db.scalar(
        select(records.c.id).where(
            records.c.tbl == "block", records.c.space_id == space["id"], records.c.alive.is_(True),
            records.c.data["permissions"].contains([{"type": "user_permission", "user_id": user_id}]),
        ).limit(1)
    )
    return "guest" if row else "none"


async def profile_of(lookup: Lookup, space: dict, viewer_id: str, user_id: str) -> dict | None:
    if await lookup.get("lit_user", user_id) is None:
        return None
    role = await role_in(lookup.db, space, user_id)
    if role == "none":
        return None
    teams = [
        {
            "id": t["id"], "name": t.get("name"), "icon": t.get("icon") or "",
            "owner": any(m.get("user_id") == user_id and m.get("role") == "owner" for m in t["membership"]),
        }
        for t in await records_in_space(lookup.db, "team", space["id"])
        if t.get("alive") is not False and not t.get("archived_by")
        and isinstance(t.get("membership"), list)
        and any(isinstance(m, dict) and m.get("user_id") == user_id for m in t["membership"])
        and team_visible_to(t, space, viewer_id)
    ]
    settings_rec = await lookup.get("user_settings", user_id) or {}
    prefs = settings_rec.get("settings") if isinstance(settings_rec.get("settings"), dict) else {}
    # 직함이 따로 없으면 사내 로그인이 채운 '<팀명> <직급>'
    title = prefs.get("profile_title") or " ".join(
        v for v in (prefs.get("department"), prefs.get("job_title")) if isinstance(v, str) and v
    )
    return {
        "userId": user_id, "role": role, "teams": teams,
        # 같은 워크스페이스 멤버에게만 현지 시간을 보여 준다
        "timeZone": effective_time_zone(prefs) if role != "guest" else None,
        "title": title[:120] if isinstance(title, str) else "",
    }


async def _member_space(lookup: Lookup, space_id: Any, uid: str) -> dict:
    space = await lookup.space(space_id if isinstance(space_id, str) else None)
    if not space or not is_space_member(space, uid):
        raise NotFoundError("워크스페이스를 찾을 수 없습니다.")
    return space


async def _guest_ids(db: AsyncSession, space_id: str) -> set[str]:
    res = await db.execute(
        select(records.c.data["permissions"]).where(
            records.c.tbl == "block", records.c.space_id == space_id, records.c.alive.is_(True),
            records.c.data["permissions"].contains([{"type": "user_permission"}]),
        ).limit(5000)
    )
    ids: set[str] = set()
    for (perms,) in res:
        for p in perms if isinstance(perms, list) else []:
            if isinstance(p, dict) and p.get("type") == "user_permission" and p.get("user_id") and p.get("role") != "none":
                ids.add(p["user_id"])
    return ids


@rpc("getPeopleDirectory")
async def get_people_directory(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    space = await _member_space(lookup, body.get("spaceId"), uid)
    if not _setting(space, "people_profiles_enabled") and not is_space_admin(space, uid):
        return {"people": [], "disabled": True, "recordMap": {}}
    q = str(body.get("query") or "").strip().lower()
    vis = UserVisibility(lookup, uid)
    rm = RecordMapBuilder(lookup, uid)
    ids = set(member_ids(space))
    if body.get("includeGuests"):
        ids |= await _guest_ids(ctx.db, space["id"])
    found: list[tuple[dict, str]] = []
    for pid in ids:
        u = await lookup.get("lit_user", pid)
        if not u:
            continue
        shown = await vis.user(u)
        if q and q not in f"{shown.get('name') or ''} {shown.get('email') or ''}".lower():
            continue
        p = await profile_of(lookup, space, uid, pid)
        if not p:
            continue
        found.append((p, shown.get("name") or ""))
        await rm.add("lit_user", u, "reader")
    found.sort(key=lambda x: (ROLE_ORDER[x[0]["role"]], x[1]))
    return {"people": [p for p, _ in found], "recordMap": rm.map}


@rpc("getPersonProfile")
async def get_person_profile(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    space = await _member_space(lookup, body.get("spaceId"), uid)
    target = str(body.get("userId") or "")
    profiles_on = _setting(space, "people_profiles_enabled")
    cards_on = _setting(space, "hover_cards_enabled")
    activity_on = _setting(space, "people_activity_enabled")
    profile = await profile_of(lookup, space, uid, target)
    if not profile:
        raise NotFoundError("사람을 찾을 수 없습니다.")
    rm = RecordMapBuilder(lookup, uid)
    await rm.add("lit_user", await lookup.get("lit_user", target), "reader")
    recent: list[dict] = []
    if body.get("withActivity") and profiles_on:
        # 그 사람이 마지막으로 고친 페이지 중 보는 사람이 열 수 있는 것
        res = await ctx.db.execute(
            select(records.c.data).where(
                records.c.tbl == "block", records.c.space_id == space["id"], records.c.alive.is_(True),
                records.c.data["type"].astext.in_(PAGE_TYPES),
                records.c.data["last_edited_by_id"].astext == target,
            ).order_by(records.c.last_edited_time.desc()).limit(200)
        )
        for b in res.scalars().all():
            if await effective_role(lookup, b["id"], uid) == "none":
                continue
            if activity_on:
                await rm.add("block", b)
            recent.append({"pageId": b["id"], "editedTime": b.get("last_edited_time")})
            if len(recent) >= 12:
                break
        if not activity_on:
            recent = []
    return {
        "profile": profile, "profilesEnabled": profiles_on, "hoverCardsEnabled": cards_on,
        "activityEnabled": activity_on, "recentPages": recent,
        "collaborators": [],  # 활동 기록이 아직 없다(기록 계획에서 채운다)
        "recordMap": rm.map,
    }


@rpc("searchPeople")
async def search_people(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    space = await _member_space(lookup, body.get("spaceId"), uid)
    q = str(body.get("query") or "").strip().lower()
    if not q:
        return {"userIds": [], "recordMap": {}}
    try:
        limit = min(int(body.get("limit") or 5), 20)
    except (TypeError, ValueError):
        limit = 5
    limit = max(limit, 1)
    vis = UserVisibility(lookup, uid)
    rm = RecordMapBuilder(lookup, uid)
    out: list[str] = []
    for pid in member_ids(space):
        u = await lookup.get("lit_user", pid)
        if not u or pid in out:
            continue
        shown = await vis.user(u)
        hay = f"{shown.get('name') or ''} {shown.get('email') or ''}".lower()
        if not any(w.startswith(q) for w in hay.split()) and q not in hay:
            continue
        out.append(pid)
        await rm.add("lit_user", u, "reader")
        if len(out) >= limit:
            break
    return {"userIds": out, "recordMap": rm.map}
