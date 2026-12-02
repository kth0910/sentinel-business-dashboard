"""공유 메뉴 RPC: 원본 apps/server/src/api/modules/sharing.ts의 getPageSharing·invitePagePermissions를 옮긴 것.

원본과 다른 점(공유 계획 결정): 웹 게시·공개 링크는 쓰지 않아 일반 접근에 공개 분기가 없고 `published`는 늘 None,
`space.allowPublic`은 늘 거짓. 제한 멤버는 지원하지 않아 `restrictedIds`는 빈 목록. 사람 목록의 출처 제목과
`unlinkedFrom` 제목은 보는 사람이 그 블록을 읽을 수 있을 때만 보낸다(원본은 늘 보낸다).
초대는 이미 있는 계정만 넣는다(원본은 모르는 이메일로 계정을 만든다). 무료 요금제 게스트 수 제한은 옮기지 않았다.
"""
from typing import Any

from app.databases.common import apply_as_user, record_map_of, require_user
from app.members.common import parse_invitees, users_by_invitee
from app.notifications.notify import push_notification
from app.records.permissions import RANK, Lookup, effective_role, is_space_member, role_at_least, team_visible_to
from app.records.recordmap import RecordMapBuilder
from app.records.richtext import to_plain_text
from app.records.seed import ensure_user_records
from app.records.serverwrite import ServerWrite
from app.records.store import now_ms
from app.rpc.errors import NotFoundError, PermissionDenied, ValidationError
from app.rpc.registry import RpcContext, rpc
from app.sharing.policy import GUESTS_OFF_MESSAGE, guests_disabled, new_guest_ids, team_of_block

PAGE_ROLES = ("editor", "read_and_write", "content_only_editor", "comment_only", "reader")
PAGE_NOT_FOUND = "페이지를 찾을 수 없습니다."
_CONTAINER_TYPES = ("page", "collection_view_page", "collection_view")


def _d(v: Any) -> dict:
    return v if isinstance(v, dict) else {}


def _perms(b: dict) -> list[dict]:
    p = b.get("permissions")
    return [x for x in p if isinstance(x, dict)] if isinstance(p, list) else []


def _rank(role: Any) -> float:
    return RANK.get(role, 0) if isinstance(role, str) else 0


async def block_ancestors(lookup: Lookup, b: dict) -> list[dict]:
    """블록의 조상(가까운 것부터). 데이터베이스 행은 데이터베이스 블록으로 건너뛴다. 60단계까지."""
    out: list[dict] = []
    cur: dict | None = b
    for _ in range(60):
        if not cur:
            break
        pt = cur.get("parent_table")
        if pt == "block":
            cur = await lookup.block(cur.get("parent_id"))
        elif pt == "collection":
            col = await lookup.collection(cur.get("parent_id"))
            cur = await lookup.block(col.get("parent_id")) if col else None
        else:
            break
        if cur:
            out.append(cur)
    return out


async def title_of(lookup: Lookup, b: dict | None) -> str:
    if not b:
        return ""
    if b.get("type") == "collection_view_page" and b.get("collection_id"):
        col = await lookup.collection(b["collection_id"])
        t = to_plain_text(col.get("name")) if col else ""
        if t:
            return t
    return to_plain_text(_d(b.get("properties")).get("title"))


async def _readable_title(lookup: Lookup, b: dict | None, user_id: str) -> str:
    """보는 사람이 읽을 수 없는 블록의 제목은 빈 문자열."""
    if not b or await effective_role(lookup, b["id"], user_id) == "none":
        return ""
    return await title_of(lookup, b)


def _team_access(team: dict | None, role: Any, source_id: str) -> dict:
    team = team or {}
    membership = team.get("membership")
    return {
        "kind": "team", "role": role, "teamId": team.get("id"), "teamName": team.get("name") or "",
        "teamIcon": team.get("icon") or "", "memberCount": len(membership) if isinstance(membership, list) else 0,
        "sourceId": source_id,
    }


async def general_access(lookup: Lookup, chain: list[dict]) -> dict:
    """원본 generalAccess(공개 분기 뺌): 사슬에서 처음 만나는 워크스페이스·팀 권한, 없으면 뿌리의 자리로 정한다."""
    for b in chain:
        perms = _perms(b)
        sp = next((p for p in perms if p.get("type") == "space_permission" and p.get("role") != "none"), None)
        if sp:
            return {"kind": "workspace", "role": sp.get("role"), "sourceId": b["id"]}
        tp = next(
            (p for p in perms if p.get("type") == "team_permission" and p.get("team_id") and p.get("role") != "none"), None
        )
        if tp:
            return _team_access(await lookup.team(tp["team_id"]), tp.get("role"), b["id"])
    root = chain[-1] if chain else None
    if root and root.get("parent_table") == "space" and not _perms(root):
        # 권한 목록이 없는 공간 직속 페이지: 멤버 모두가 자기 워크스페이스 역할로 본다
        return {"kind": "workspace", "role": "read_and_write", "sourceId": root["id"], "implicit": True}
    if root and root.get("parent_table") == "team":
        team = await lookup.team(root.get("parent_id"))
        role = _d(_d(team).get("settings")).get("default_page_role") or "editor"
        return _team_access(team, role, root["id"])
    return {"kind": "private", "role": "none", "sourceId": None}


def _space_groups(space: dict | None) -> list[dict]:
    g = _d(_d(space).get("settings")).get("groups")
    return [x for x in g if isinstance(x, dict) and x.get("id")] if isinstance(g, list) else []


def _member_ids(space: dict | None) -> list[str]:
    return [
        p["user_id"] for p in _perms(_d(space))
        if p.get("type") == "user_permission" and p.get("user_id") and p.get("role") != "none"
    ]


async def load_page(lookup: Lookup, page_id: Any, user_id: str) -> tuple[dict, str]:
    """페이지와 보는 사람의 역할. 없거나 역할이 none이면 404."""
    page = await lookup.block(page_id)
    role = await effective_role(lookup, page["id"], user_id) if page else "none"
    if not page or role == "none":
        raise NotFoundError(PAGE_NOT_FOUND)
    return page, role


@rpc("getPageSharing")
async def get_page_sharing(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    page, my_role = await load_page(lookup, body.get("pageId"), uid)
    space = await lookup.space(page.get("space_id"))
    full_chain = [page, *await block_ancestors(lookup, page)]
    # 공유를 끊은 페이지는 그 위에서 상속하지 않는다
    cut = next((i for i, b in enumerate(full_chain) if b.get("permissions_unlinked")), None)
    chain = full_chain if cut is None else full_chain[: cut + 1]

    users: dict[str, dict] = {}
    for b in chain:
        for p in _perms(b):
            # 데이터베이스 "만들기만 가능" = 역할 none + can_create_pages_in_collection
            if p.get("type") != "user_permission" or not isinstance(p.get("user_id"), str) or not p["user_id"]:
                continue
            if p.get("role") == "none" and not p.get("can_create_pages_in_collection"):
                continue
            prev = users.get(p["user_id"])
            if not prev or _rank(p.get("role")) > _rank(prev["role"]):
                users[p["user_id"]] = {"userId": p["user_id"], "role": p.get("role"), "sourceId": b["id"],
                                       "inherited": b["id"] != page["id"]}

    space_groups = _space_groups(space)
    all_member_ids = _member_ids(space)
    # 그룹에 남아 있어도 워크스페이스를 떠난 사람은 그룹 권한을 받지 않으므로(역할 계산) 세지 않는다
    def count(g: dict) -> int:
        return len([i for i in g.get("member_ids") or [] if i in all_member_ids])

    group_rows: dict[str, dict] = {}
    for b in chain:
        for p in _perms(b):
            if p.get("type") != "group_permission" or not p.get("group_id") or p.get("role") == "none":
                continue
            g = next((x for x in space_groups if x["id"] == p["group_id"]), None)
            if not g:
                continue
            prev = group_rows.get(g["id"])
            if not prev or _rank(p.get("role")) > _rank(prev["role"]):
                group_rows[g["id"]] = {
                    "groupId": g["id"], "name": g.get("name"), "memberCount": count(g),
                    "role": p.get("role"), "sourceId": b["id"], "inherited": b["id"] != page["id"],
                }

    viewer_is_member = is_space_member(space, uid)
    # 워크스페이스 멤버 디렉터리(초대 제안)는 멤버에게만. 게스트는 이 페이지에 접근할 수 있는 사람만 본다
    member_ids = all_member_ids if viewer_is_member else []
    rm = RecordMapBuilder(lookup, uid)
    for id in dict.fromkeys([*users, *member_ids, uid]):
        await rm.add("lit_user", await lookup.get("lit_user", id), "reader")
    for b in full_chain:
        await rm.add("block", b)  # 읽을 수 없는 조상은 add가 뺀다
    ga = await general_access(lookup, chain)
    if ga["kind"] == "team" and ga.get("teamId"):
        team = await lookup.team(ga["teamId"])
        await rm.add("team", team)
        # 볼 수 없는 팀(게스트, private 팀 밖 멤버)에게는 팀 이름·아이콘을 보내지 않는다(팀 레코드도 위에서 빠진다)
        if not team_visible_to(team, space, uid):
            ga = {**ga, "teamName": "", "teamIcon": ""}

    rows = [
        {**u, "isGuest": u["userId"] not in all_member_ids, "isRestricted": False,
         "sourceTitle": await _readable_title(lookup, await lookup.block(u["sourceId"]), uid)}
        for u in users.values()
    ]
    rows.sort(key=lambda u: (u["userId"] != uid, -_rank(u["role"])))

    unlinked_from = None
    if page.get("permissions_unlinked"):
        anc = next((b for b in full_chain[1:] if b.get("type") in _CONTAINER_TYPES), None)
        root = full_chain[-1]
        team = await lookup.team(root.get("parent_id")) if root.get("parent_table") == "team" else None
        if anc:
            unlinked_from = {"kind": "page", "id": anc["id"], "title": await _readable_title(lookup, anc, uid)}
        elif team:
            title = (team.get("name") or "") if team_visible_to(team, space, uid) else ""
            unlinked_from = {"kind": "teamspace", "id": team["id"], "title": title}

    sp = _d(space)
    return {
        "pageId": page["id"], "myRole": my_role, "canManage": role_at_least(my_role, "editor"),
        "unlinked": bool(page.get("permissions_unlinked")), "unlinkedFrom": unlinked_from,
        "users": rows, "memberIds": member_ids, "generalAccess": ga,
        "restrictedIds": [], "restrictedAddProblem": None,
        "groups": list(group_rows.values()),
        "availableGroups": [
            {"groupId": g["id"], "name": g.get("name"), "memberCount": count(g)} for g in space_groups
        ] if viewer_is_member else [],
        "published": None,
        "space": {"id": sp.get("id"), "name": sp.get("name"), "domain": sp.get("domain"), "icon": sp.get("icon"),
                  "allowPublic": False},
        "recordMap": rm.map,
    }


@rpc("invitePagePermissions")
async def invite_page_permissions(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """공유 › 초대: 사내 아이디·이메일(`emails`), 계정 ID(`userIds`), 그룹(`groupIds`)에 같은 역할을 준다.
    검사를 모두 마친 뒤 권한 쓰기 한 번(apply_as_user), 이어서 알림을 따로 저장한다."""
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    page, my_role = await load_page(lookup, body.get("pageId"), uid)
    if not role_at_least(my_role, "editor"):
        raise PermissionDenied("전체 권한이 있는 사람만 다른 사람을 초대할 수 있습니다.")
    role = body.get("role") if body.get("role") in PAGE_ROLES else "editor"
    # 하나라도 없는 아이디·이메일이면 여기서 400(아무것도 쓰지 않고, 계정도 만들지 않는다)
    found = await users_by_invitee(ctx.db, parse_invitees(body.get("emails")))
    targets = [u.id for u in found]
    raw_ids = body.get("userIds")
    asked = [str(i) for i in raw_ids[:100]] if isinstance(raw_ids, list) else []
    known = await lookup.get_many("lit_user", asked)
    targets += [i for i in dict.fromkeys(asked) if known.get(i) and i not in targets]

    space = await lookup.space(page.get("space_id"))
    space_groups = _space_groups(space)
    raw_groups = body.get("groupIds")
    groups = [
        gid for gid in dict.fromkeys(str(g) for g in (raw_groups if isinstance(raw_groups, list) else []))
        if any(g["id"] == gid for g in space_groups)
    ][:50]
    if groups and not is_space_member(space, uid):
        raise PermissionDenied("워크스페이스 멤버만 그룹과 공유할 수 있습니다.")
    if not targets and not groups:
        raise ValidationError("초대할 아이디나 이메일을 입력하세요.")

    now = now_ms()
    before = _perms(page)
    perms = [
        p for p in before
        if not (p.get("type") == "user_permission" and p.get("user_id") in targets)
        and not (p.get("type") == "group_permission" and p.get("group_id") in groups)
    ]
    perms += [{"type": "user_permission", "role": role, "user_id": i, "added_timestamp": now} for i in targets]
    perms += [{"type": "group_permission", "role": role, "group_id": g, "added_timestamp": now} for g in groups]
    # guard도 같은 정책으로 거절하지만 정해진 문구로 바뀌므로, 화면에 이유를 보이려고 쓰기 전에 먼저 본다
    if new_guest_ids(space, before, perms) and guests_disabled(space, await team_of_block(lookup.get, page["id"]), uid):
        raise PermissionDenied(GUESTS_OFF_MESSAGE)

    changes = await apply_as_user(ctx, uid, page.get("space_id"), [{
        "pointer": {"table": "block", "id": page["id"], "spaceId": page.get("space_id")},
        "path": [], "command": "update", "args": {"permissions": perms},
    }])
    # 그룹 멤버도 개별 초대처럼 알림을 받는다
    for g in space_groups:
        if g["id"] in groups:
            members = [m for m in g.get("member_ids") or [] if isinstance(m, str) and m not in targets]
            known = await lookup.get_many("lit_user", members)
            targets += [m for m in dict.fromkeys(members) if known.get(m)]
    title = await title_of(lookup, page)
    # 알림·응답은 지금 이 페이지를 볼 수 있는 사람만(그룹에 남은 전 멤버는 빠진다). 쓰기 뒤 상태로 새로 계산한다
    after = Lookup(ctx.db)
    targets = [i for i in targets if await effective_role(after, page["id"], i) != "none"]
    async with ServerWrite(ctx.db) as w:
        # 아직 로그인하지 않은 사내 계정도 공유 목록에 이름이 보이게 lit_user 등을 만든다(계정은 이미 있다)
        for user in found:
            await ensure_user_records(w.db, user)
        for i in targets:
            if i != uid:
                await push_notification(
                    w, user_id=i, space_id=page.get("space_id"), type="invite", navigable_block_id=page["id"],
                    actor_id=uid, activity={"page_id": page["id"], "role": role, "title": title},
                )
    rm = RecordMapBuilder(after, uid)
    for ch in changes:
        await rm.add(ch.table, ch.record)
    for i in targets:
        await rm.add("lit_user", await rm.lookup.get("lit_user", i), "reader")
    return {"userIds": targets, "recordMap": rm.map}


SHARING_DENIED = "전체 권한이 있는 사람만 공유를 바꿀 수 있습니다."


async def _managed_page(lookup: Lookup, page_id: Any, user_id: str) -> dict:
    """공유를 바꿀 페이지: 없거나 휴지통이거나 역할 none이면 404, editor가 아니면 403."""
    page, role = await load_page(lookup, page_id, user_id)
    if page.get("alive") is False:
        raise NotFoundError(PAGE_NOT_FOUND)
    if role != "editor":
        raise PermissionDenied(SHARING_DENIED)
    return page


def _page_role(v: Any, default: str) -> str:
    return v if v in PAGE_ROLES else default


def _team_role(v: Any, default: str) -> str:
    """팀 설정의 페이지 역할(permissions.team_page_role과 같은 규칙): none은 접근 없음 그대로, 모르는 값은 기본값."""
    return v if v in (*PAGE_ROLES, "none") else default


@rpc("restrictPageAccess")
async def restrict_page_access(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """원본 restrictPageAccess(공개 링크 줄 뺌): 지금 접근을 페이지로 복사하고 부모와 공유를 끊는다.
    같은 호출로 한 사람·그룹을 빼거나 역할을 바꾸거나 일반 접근을 바꿀 수 있고, 보낸 사람은 늘 editor로 남는다."""
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    page = await _managed_page(lookup, body.get("pageId"), uid)
    remove_user, remove_group = body.get("removeUserId"), body.get("removeGroupId")
    user_id, group_id, general = body.get("userId"), body.get("groupId"), body.get("general")
    new_role = body.get("role") if body.get("role") in PAGE_ROLES else None
    change = bool(remove_user or remove_group or (user_id and new_role) or (group_id and new_role)
                  or general in ("private", "workspace"))
    if page.get("permissions_unlinked") and not change:
        return {"unlinked": True, "recordMap": {}}

    chain = [page, *await block_ancestors(lookup, page)]
    merged: dict[str, dict] = {}

    def keep(key: str, p: dict) -> None:
        prev = merged.get(key)
        if not prev or _rank(p.get("role")) > _rank(prev.get("role")):
            merged[key] = dict(p)

    stopped = False  # 공유를 끊은 블록에서 멈췄으면 그 위(팀·워크스페이스 기본 권한)는 지금 접근에 없다
    for b in chain:
        for p in _perms(b):
            t = p.get("type")
            if p.get("role") == "none":
                continue
            if t == "user_permission" and p.get("user_id"):
                keep(f"u:{p['user_id']}", p)
            elif t == "group_permission" and p.get("group_id"):
                keep(f"g:{p['group_id']}", p)
            elif t == "space_permission":
                keep("space", p)
            elif t == "team_permission" and p.get("team_id"):
                keep(f"t:{p['team_id']}", p)
        if b.get("permissions_unlinked"):
            stopped = True
            break
    root = chain[-1]
    # 뿌리의 자리에서 오는 접근은 역할 계산(effective_role·team_page_role)과 같은 규칙으로 복사한다. 원본은 맨 위
    # 뿌리를 늘 보고 팀 역할 none을 기본값으로 바꿔, 지금보다 넓게 복사할 수 있었다(공유 최종 검토 I3)
    if not stopped:
        if root.get("parent_table") == "team":
            team = await lookup.team(root.get("parent_id"))
            if team:
                settings = _d(team.get("settings"))
                member_role = _team_role(settings.get("default_page_role"), "editor")
                if member_role != "none":
                    keep(f"t:{team['id']}", {"type": "team_permission", "team_id": team["id"], "role": member_role})
                for m in team.get("membership") or []:
                    if isinstance(m, dict) and m.get("role") == "owner" and m.get("user_id"):
                        keep(f"u:{m['user_id']}", {"type": "user_permission", "user_id": m["user_id"], "role": "editor"})
                everyone_role = _team_role(settings.get("workspace_page_role"), "read_and_write")
                open_team = settings.get("type") not in ("closed", "private") and not team.get("archived_by")
                if open_team and everyone_role != "none":
                    keep("space", {"type": "space_permission", "role": everyone_role})
        elif root.get("parent_table") == "space" and not _perms(root):
            keep("space", {"type": "space_permission", "role": "editor"})

    if remove_user:
        merged.pop(f"u:{remove_user}", None)
    if remove_group:
        merged.pop(f"g:{remove_group}", None)
    now = now_ms()
    # 한 사람·그룹의 역할 바꾸기(보낸 사람 본인은 아래에서 editor로 남는다)
    if user_id and new_role and str(user_id) != uid and await lookup.get("lit_user", str(user_id)):
        merged[f"u:{user_id}"] = {"type": "user_permission", "user_id": str(user_id), "role": new_role,
                                  "added_timestamp": now}
    if group_id and new_role and f"g:{group_id}" in merged:
        merged[f"g:{group_id}"] = {**merged[f"g:{group_id}"], "role": new_role}
    if general == "private":
        merged = {k: v for k, v in merged.items() if k != "space" and not k.startswith("t:")}
    elif general == "workspace":
        merged["space"] = {"type": "space_permission", "role": _page_role(body.get("generalRole"), "read_and_write"),
                           "added_timestamp": now}
    merged[f"u:{uid}"] = {"type": "user_permission", "user_id": uid, "role": "editor", "added_timestamp": now}
    perms = list(merged.values())
    before = _perms(page)
    own = (page.get("permissions_pre_unlink") or []) if page.get("permissions_unlinked") else before
    space = await lookup.space(page.get("space_id"))
    # guard도 막지만 정해진 문구로 바뀌므로, 화면에 이유를 보이려고 먼저 본다
    if new_guest_ids(space, before, perms) and guests_disabled(space, await team_of_block(lookup.get, page["id"]), uid):
        raise PermissionDenied(GUESTS_OFF_MESSAGE)

    changes = await apply_as_user(ctx, uid, page.get("space_id"), [{
        "pointer": {"table": "block", "id": page["id"], "spaceId": page.get("space_id")}, "path": [],
        "command": "update", "args": {"permissions": perms, "permissions_unlinked": True, "permissions_pre_unlink": own},
    }])
    return {"unlinked": True, "permissions": len(perms), "recordMap": await record_map_of(ctx.db, uid, changes)}


@rpc("restoreInheritedAccess")
async def restore_inherited_access(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """원본 restoreInheritedAccess: 끊기 전 자기 목록으로 되돌리고 다시 부모에서 상속한다."""
    uid = require_user(ctx)
    page = await _managed_page(Lookup(ctx.db), body.get("pageId"), uid)
    if not page.get("permissions_unlinked"):
        return {"unlinked": False, "recordMap": {}}
    changes = await apply_as_user(ctx, uid, page.get("space_id"), [{
        "pointer": {"table": "block", "id": page["id"], "spaceId": page.get("space_id")}, "path": [],
        "command": "update", "args": {"permissions": page.get("permissions_pre_unlink") or [],
                                      "permissions_unlinked": None, "permissions_pre_unlink": None},
    }])
    return {"unlinked": False, "recordMap": await record_map_of(ctx.db, uid, changes)}
