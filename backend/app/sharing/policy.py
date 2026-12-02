"""공유 쓰기 정책: 원본 apps/server/src/policy.ts의 공유 부분(teamOfBlock, isSpaceOwner, permissionChangeProblem,
createdSharingProblem, policyProblem('invite_guest'))을 옮긴 것.

원본과 다른 점(공유 계획 결정): 웹 게시·공개 링크는 쓰지 않아 public_permission을 새로 쓰거나 넓히면 항상 거절한다
(지우기·역할 none은 허용). 전체 권한이 없는 사람의 이동은 옮긴 사람의 역할이 올라가거나, 옮긴 페이지의 접근이 누구에게든
넓어지거나, 전체 권한이 있던 사람이 그 권한을 잃으면 막는다(move_problem, 공유 최종 검토 B1). 게스트가 있는 페이지를 게스트를
막은 곳으로 옮겨 들이는 것은 워크스페이스 소유자만(moved_guests_problem, B2). 위에서 상속해 이미 접근이 있는 게스트를
페이지 목록에 옮겨 적는 것은 새 게스트가 아니다(added_guest_ids, B3).
옮기지 않은 것: 무료 요금제 게스트 수 제한, 제한 멤버, 게스트 초대 요청, 공개 폼.
원본에 있는 거절 사유는 guard 기록용이라 원본 영어 그대로 둔다(화면에는 정해진 문구가 간다). 원본에 없는 사유는 한국어.
"""
import json
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from sqlalchemy import text

from app.records.pages import OUTLINE_TYPES
from app.records.permissions import (
    MAX_WALK,
    RANK,
    Lookup,
    effective_role,
    is_space_member,
    max_role,
    team_membership,
    team_page_role,
)
from app.records.store import children_of

if TYPE_CHECKING:
    from app.records.guard import TxGuard

PUBLIC_OFF = "공개 링크와 웹 게시가 꺼져 있습니다."
GUESTS_OFF = "여기서는 멤버가 페이지에 게스트를 초대할 수 없습니다. 관리자에게 초대를 부탁하세요."
MOVE_RAISES_ROLE = "전체 권한이 있는 사람만 이 페이지를 여기로 옮길 수 있습니다."
MOVE_WIDENS = "전체 권한이 없으면 다른 사람의 접근이 넓어지는 곳으로 페이지를 옮길 수 없습니다."
MOVE_LOCKS_OUT = "전체 권한이 없으면 전체 권한이 있는 사람이 그 권한을 잃는 곳으로 페이지를 옮길 수 없습니다."
GUESTS_MOVED_IN = "게스트가 있는 페이지는 워크스페이스 소유자만 게스트를 막은 곳으로 옮길 수 있습니다."
# 정해진 문구라 기록 내용을 드러내지 않으므로 applyChanges가 거절 사유로 화면에 그대로 보낸다
PUBLIC_MOVE_REFUSALS = (MOVE_RAISES_ROLE, MOVE_WIDENS, MOVE_LOCKS_OUT, GUESTS_MOVED_IN)
# RPC가 쓰기 전에 먼저 검사할 때 화면에 보낼 문구
GUESTS_OFF_MESSAGE = "이 워크스페이스에서는 게스트를 초대할 수 없습니다. 관리자에게 부탁하세요."

def _d(v: Any) -> dict:
    return v if isinstance(v, dict) else {}


def _l(v: Any) -> list:
    return v if isinstance(v, list) else []


async def team_of_block(get: Callable[[str, Any], Awaitable[dict | None]], block_id: str | None) -> dict | None:
    """원본 teamOfBlock: 블록이 들어 있는 팀(부모 페이지·데이터베이스를 따라 올라감). 없으면 None.
    원본은 200단계까지지만 역할 계산(effective_role)과 같은 MAX_WALK까지 본다: 더 깊은 팀 페이지가 팀의 게스트 금지를 피하지
    못하게(공유 최종 검토 3차)."""
    cur = await get("block", block_id) if block_id else None
    for _ in range(MAX_WALK):
        if not cur:
            return None
        pt = cur.get("parent_table")
        if pt == "team":
            return await get("team", cur.get("parent_id"))
        if pt == "block":
            cur = await get("block", cur.get("parent_id"))
        elif pt == "collection":
            col = await get("collection", cur.get("parent_id"))
            cur = await get("block", col.get("parent_id")) if col else None
        else:
            return None
    return None


def is_space_owner(space: dict | None, user_id: str | None) -> bool:
    return bool(user_id) and any(
        isinstance(p, dict) and p.get("type") == "user_permission" and p.get("user_id") == user_id
        and p.get("role") == "owner"
        for p in _l(_d(space).get("permissions"))
    )


def guests_disabled(space: dict | None, team: dict | None, user_id: str) -> bool:
    """원본 policyProblem('invite_guest')(게스트 초대 요청 분기 뺌): 소유자가 아닌 사람이 게스트를 넣을 수 없는가.
    팀 settings.disable_guests는 참 = 더 엄격, 거짓 = 워크스페이스 금지의 명시적 예외."""
    if is_space_owner(space, user_id):
        return False
    flag = _d(_d(team).get("settings")).get("disable_guests")
    if flag is True:
        return True
    return bool(_d(space).get("disable_guests")) and flag is not False


def _live_user_ids(perms: list | None) -> set:
    return {
        p.get("user_id") for p in _l(perms)
        if isinstance(p, dict) and p.get("type") == "user_permission" and p.get("role") != "none"
    }


def new_guest_ids(space: dict | None, before: list | None, after: list | None) -> list[str]:
    """after에 새로 생긴 게스트(공간 멤버가 아니고 before에 살아 있는 user_permission이 없던 사람)."""
    had = _live_user_ids(before)
    out: list[str] = []
    for p in _l(after):
        if not isinstance(p, dict) or p.get("type") != "user_permission" or p.get("role") == "none":
            continue
        uid = p.get("user_id")
        if isinstance(uid, str) and uid and uid not in had and not is_space_member(space, uid) and uid not in out:
            out.append(uid)
    return out


def _live_roles(perms: list | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for p in _l(perms):
        if isinstance(p, dict) and p.get("type") == "user_permission" and isinstance(p.get("user_id"), str):
            out[p["user_id"]] = max_role(out.get(p["user_id"], "none"), p.get("role"))
    return out


async def added_guest_ids(lookup: Lookup, space: dict | None, block_id: Any, before: list | None, after: list | None) -> list[str]:
    """new_guest_ids 중, `lookup`(저장된 상태)으로 본 이 블록의 지금 역할이 새 항목의 역할보다 낮은 사람만. 위에서 상속해
    이미 접근이 있는 게스트를 같거나 낮은 역할로 이 블록 목록에 옮겨 적는 것(restrictPageAccess의 복사)은 새 게스트가 아니다
    (공유 최종 검토 B3). 상속받던 게스트의 역할을 올리는 것은 새로 넣는 것과 같게 본다. 새 블록은 저장된 상태에 없어 모두 새 게스트."""
    ids = new_guest_ids(space, before, after)
    if not ids or not isinstance(block_id, str) or not block_id:
        return ids
    roles = _live_roles(after)
    return [i for i in ids if RANK.get(await effective_role(lookup, block_id, i), 0) < RANK.get(roles.get(i), 0)]


async def guests_blocked(lookup: Lookup, space: dict | None, block_id: str, before: list | None, after: list | None,
                         user_id: str) -> bool:
    """공유 RPC가 쓰기 전에 보는 게스트 정책(guard의 permission_change_problem과 같은 판정, 저장된 상태 기준):
    새 게스트가 있고, 그 자리가 게스트를 막았고, 그 게스트가 이미 그만한 접근을 상속받고 있지 않으면 참."""
    if not new_guest_ids(space, before, after):
        return False
    if not guests_disabled(space, await team_of_block(lookup.get, block_id), user_id):
        return False
    return bool(await added_guest_ids(lookup, space, block_id, before, after))


def _public(perms: list | None) -> list[dict]:
    return [p for p in _l(perms) if isinstance(p, dict) and p.get("type") == "public_permission" and p.get("role") != "none"]


def public_widened(before: list | None, after: list | None) -> bool:
    """after의 공개 링크 중, before에 같은 published 여부로 역할이 같거나 높은 공개 링크가 없는 것이 있으면 참
    (새로 쓰기·넓히기. 지우기·좁히기는 거짓. 공개 링크는 아무 권한도 주지 않아 역할과 published만 비교한다)."""
    prev = _public(before)
    return any(
        not any(
            bool(q.get("published")) == bool(p.get("published")) and RANK.get(q.get("role"), 0) >= RANK.get(p.get("role"), 0)
            for q in prev
        )
        for p in _public(after)
    )


async def permission_change_problem(g: "TxGuard", block: dict, before: list | None, after: list | None) -> str | None:
    """블록 공유 변경의 정책 검사(원본 permissionChangeProblem): 공개 링크를 새로 쓰거나 넓히기, 막힌 곳에 새 게스트."""
    if public_widened(before, after):
        return PUBLIC_OFF
    space = await g.get("space", block.get("space_id"))
    if not new_guest_ids(space, before, after):
        return None
    # 팀은 호출 안의 자리와 저장된 자리를 모두 본다: 팀 페이지를 잠깐 개인 페이지로 옮겨 게스트를 넣고 되돌리지 못하게
    teams = (await team_of_block(g.get, block.get("id")), await team_of_block(g.stored_lookup.get, block.get("id")))
    if not any(guests_disabled(space, team, g.user_id) for team in teams):
        return None
    return GUESTS_OFF if await added_guest_ids(g.stored_lookup, space, block.get("id"), before, after) else None


async def final_guest_problem(g: "TxGuard", stored: dict | None, final: dict) -> str | None:
    """호출 끝(finalize)의 게스트 정책: 저장된 목록에 없던 게스트가 최종 목록에 있으면 최종 자리의 팀으로 다시 본다
    (게스트를 넣고 같은 호출에서 게스트를 막는 팀 아래로 옮기지 못하게. 연산 때 검사는 그 시점·저장된 자리만 본다)."""
    space = await g.get("space", final.get("space_id"))
    before = _d(stored).get("permissions")
    if not new_guest_ids(space, before, final.get("permissions")):
        return None
    if not guests_disabled(space, await team_of_block(g.get, final.get("id")), g.user_id):
        return None
    return GUESTS_OFF if await added_guest_ids(g.stored_lookup, space, final.get("id"), before, final.get("permissions")) else None


async def created_sharing_problem(g: "TxGuard", table: str, rec: dict) -> str | None:
    """원본 createdSharingProblem의 블록 부분: 새 블록에 실은 공유는 기존 블록의 같은 변경과 같은 검사를 거친다
    (만든 사람 본인 항목은 게스트가 아니다)."""
    if table != "block" or not _l(rec.get("permissions")):
        return None
    granted = [
        p for p in rec["permissions"]
        if not (isinstance(p, dict) and p.get("type") == "user_permission" and p.get("user_id") == g.user_id)
    ]
    return await permission_change_problem(g, rec, [], granted)


async def has_outline_inside(g: "TxGuard", block: dict, limit: int = 2000) -> bool:
    """블록 자신이나 하위 블록(호출 안의 상태)에 페이지급 블록이 있는가. `limit`개를 넘게 보면 참(엄격하게).

    하위는 역할 계산처럼 parent_id로 찾는다: content에서 빼거나 지운(alive false) 블록도 다시 되살리면 이 블록에서
    상속하므로 센다. 이 블록을 부모로 둔 데이터 소스가 있으면 그 행이 이 블록에서 상속하므로 참."""
    in_call: dict[Any, list[tuple[str, str]]] = {}
    for ch in g.changed.values():
        if ch.table in ("block", "collection"):
            in_call.setdefault(ch.record.get("parent_id"), []).append((ch.table, ch.record["id"]))
    db = g.lookup.db
    queue = [block]
    seen: set = set()
    while queue:
        b = queue.pop()
        if b.get("type") in OUTLINE_TYPES:
            return True
        if b.get("id") in seen:
            continue
        seen.add(b.get("id"))
        if len(seen) > limit:
            return True
        stored = [(t, r["id"]) for t in ("block", "collection") for r in await children_of(db, t, b["id"])]
        for table, cid in dict.fromkeys([*stored, *in_call.get(b["id"], [])]):
            c = await g.get(table, cid)  # 호출 안에서 다른 곳으로 옮겼을 수 있다
            if not c or c.get("parent_id") != b["id"]:
                continue
            if table == "collection":
                return True
            if c.get("parent_table") == "block":
                queue.append(c)
    return False


def _team_joinable(team: dict | None) -> bool:
    """공간 멤버가 스스로 들어갈 수 있는 팀(guard._check_team의 self_join과 같은 조건: type이 open(없으면 open)이고 살아 있고
    보관되지 않음). 옮기기 전 쪽에서 넓게 잡으면 넓어짐을 가리므로 guard와 똑같이 둔다."""
    t = _d(team)
    return bool(t) and t.get("alive") is not False and not t.get("archived_by") and (
        (_d(t.get("settings")).get("type") or "open") == "open"
    )


def _team_everyone_role(team: dict) -> str:
    """팀 직속 뿌리에서 공간 멤버 누구나 얻을 수 있는 역할: 팀 밖 멤버 역할(workspace_page_role), 스스로 들어갈 수 있으면
    들어가서 얻는 멤버 역할(default_page_role)까지."""
    r = team_page_role({**team, "membership": []}, "\x00", True)
    if _team_joinable(team):
        r = max_role(r, team_page_role({**team, "membership": [{"user_id": "\x00", "role": "member"}]}, "\x00", True))
    return r


def _sig(v: Any) -> str:
    return json.dumps(v, sort_keys=True, separators=(",", ":"), default=str)


class _Access:
    """한 블록의 접근을 사람과 상관없이 모은 것. effective_role의 반복문과 같은 규칙으로 조상을 한 번 따라가 모으고,
    사람마다의 역할은 _People.role_for가 메모리에서 계산한다(데이터베이스 규칙 database_role_extension은 뺀다).

    grants는 사람 목록이 나중에 바뀔 수 있는 주체(그룹·팀·워크스페이스 전체)에 준 역할이다: 그룹 소유자·팀 소유자가 멤버를
    더하거나, 열린 팀에 스스로 들어가면 그 역할을 얻으므로 지금 멤버만 비교하면 옮긴 뒤에 넓히는 길이 남는다."""

    def __init__(self, space: dict | None):
        self.space = space
        self.users: dict[str, str] = {}
        self.groups: dict[str, str] = {}
        self.teams: list[tuple[dict, str]] = []  # team_permission: (팀, 역할)
        self.everyone = "none"  # space_permission
        self.space_default = False  # 공간 직속이고 권한 목록이 없는 뿌리: 멤버는 공간 역할
        self.root_team: dict | None = None  # 팀 직속 뿌리: team_page_role
        self.grants: dict[tuple, str] = {}

    def grant(self, key: tuple, role: Any) -> None:
        self.grants[key] = max_role(self.grants.get(key, "none"), role)

    def signature(self) -> str:
        return _sig([
            sorted(self.users.items()), sorted(self.groups.items()),
            sorted((str(t.get("id")), _sig(t), str(r)) for t, r in self.teams), str(self.everyone), self.space_default,
            _sig(self.root_team),
        ])


async def _access_of(lookup: Lookup, block_id: str) -> _Access:
    cur = await lookup.block(block_id)
    acc = _Access(await lookup.space(cur.get("space_id")) if cur else None)
    seen: set = set()
    while cur and cur.get("id") not in seen and len(seen) < MAX_WALK:
        seen.add(cur.get("id"))
        for p in _l(cur.get("permissions")):
            if not isinstance(p, dict):
                continue
            kind, role = p.get("type"), p.get("role")
            if kind == "user_permission" and isinstance(p.get("user_id"), str) and p["user_id"]:
                acc.users[p["user_id"]] = max_role(acc.users.get(p["user_id"], "none"), role)
            elif kind == "group_permission" and isinstance(p.get("group_id"), str) and p["group_id"]:
                acc.groups[p["group_id"]] = max_role(acc.groups.get(p["group_id"], "none"), role)
                acc.grant(("group", p["group_id"]), role)
            elif kind == "team_permission" and isinstance(p.get("team_id"), str) and p["team_id"]:
                team = await lookup.team(p["team_id"])
                if team:
                    acc.teams.append((team, role if isinstance(role, str) else "none"))
                    acc.grant(("team", p["team_id"]), role)
                    if _team_joinable(team):
                        acc.grant(("everyone",), role)
            elif kind == "space_permission":
                acc.everyone = max_role(acc.everyone, role)
                acc.grant(("everyone",), role)
        if cur.get("permissions_unlinked"):
            break
        pt = cur.get("parent_table")
        if pt == "space":
            acc.space_default = not _l(cur.get("permissions"))
            if acc.space_default:
                acc.grant(("everyone",), "editor")  # 멤버의 공간 역할(owner·membership_admin·editor 모두 editor)
            break
        if pt == "team":
            acc.root_team = await lookup.team(cur.get("parent_id"))
            if acc.root_team:
                # 팀 소유자는 늘 editor이고 다른 멤버를 소유자로 올릴 수 있다
                acc.grant(("team", acc.root_team.get("id")), "editor")
                acc.grant(("everyone",), _team_everyone_role(acc.root_team))
            break
        if pt == "collection":
            col = await lookup.collection(cur.get("parent_id"))
            cur = await lookup.block(col.get("parent_id")) if col else None
            continue
        if pt == "block":
            cur = await lookup.block(cur.get("parent_id"))
            continue
        break
    return acc


class _People:
    """공간의 멤버·공간 역할·그룹 멤버·팀 멤버를 한 번만 풀어 두고 사람마다 역할을 계산한다(사람 수에 비례)."""

    def __init__(self, space: dict | None):
        self.members: set[str] = set()
        self.space_roles: dict[str, str] = {}
        for p in _l(_d(space).get("permissions")):
            if isinstance(p, dict) and p.get("type") == "user_permission" and isinstance(p.get("user_id"), str):
                uid, r = p["user_id"], p.get("role")
                if r != "none":
                    self.members.add(uid)
                self.space_roles[uid] = max_role(
                    self.space_roles.get(uid, "none"), "editor" if r in ("owner", "membership_admin") else r
                )
        self.groups: dict[str, set] = {}
        for grp in _l(_d(_d(space).get("settings")).get("groups")):
            if isinstance(grp, dict) and isinstance(grp.get("id"), str) and isinstance(grp.get("member_ids"), list):
                self.groups.setdefault(grp["id"], set()).update(m for m in grp["member_ids"] if isinstance(m, str))
        # id(팀 레코드) → (레코드, user_id → 첫 멤버 항목). 레코드를 함께 쥐어 id가 다시 쓰이지 않게 한다
        self._teams: dict[int, tuple[dict, dict[str, dict]]] = {}

    def team_members(self, team: dict) -> dict[str, dict]:
        hit = self._teams.get(id(team))
        if hit is None:
            ms: dict[str, dict] = {}
            for m in _l(team.get("membership")):
                if isinstance(m, dict) and isinstance(m.get("user_id"), str):
                    ms.setdefault(m["user_id"], m)
            hit = self._teams[id(team)] = (team, ms)
        return hit[1]

    def role_for(self, acc: _Access, uid: str) -> str:
        member = uid in self.members
        r = acc.users.get(uid, "none")
        if member:
            for gid, role in acc.groups.items():
                if uid in self.groups.get(gid, ()):
                    r = max_role(r, role)
            for team, role in acc.teams:
                if uid in self.team_members(team):
                    r = max_role(r, role)
            r = max_role(r, acc.everyone)
            if acc.space_default:
                r = max_role(r, self.space_roles.get(uid, "none"))
        if acc.root_team is not None:
            m = self.team_members(acc.root_team).get(uid)
            r = max_role(r, team_page_role({**acc.root_team, "membership": [m] if m else []}, uid, member))
        return r


def _widened_grant(before: _Access, after: _Access) -> bool:
    """옮긴 뒤 그룹·팀·워크스페이스 전체에 준 역할이 옮기기 전보다 높은가(그룹·팀 멤버는 모두 공간 멤버라 옮기기 전
    워크스페이스 전체 역할이 같거나 높으면 넓어진 것이 아니다)."""
    everyone = RANK.get(before.grants.get(("everyone",)), 0)
    return any(
        RANK.get(role, 0) > max(RANK.get(before.grants.get(key), 0), everyone)
        for key, role in after.grants.items()
    )


async def move_sharing_problem(g: "TxGuard", block: dict) -> str | None:
    """옮긴 블록의 접근을 저장된 상태와 호출 끝 상태로 비교한다(공유 최종 검토 B1). 누구든 역할이 올라가거나 그룹·팀·워크스페이스
    전체에 준 역할이 올라가면 MOVE_WIDENS, 전체 권한(editor)이 있던 사람이 그 권한을 잃으면 MOVE_LOCKS_OUT. 접근이 좁아지기만
    하는 것(전체 권한자는 그대로)은 허용.

    근사와 한계: 옮긴 블록 자신의 접근만 본다. 하위 블록의 역할은 (하위 자신의 목록, 옮긴 블록 위쪽에서 오는 역할)의 최댓값이라
    옮긴 블록에서 아무도 넓어지지 않고 전체 권한자가 그대로면 하위도 그렇다. 데이터베이스 규칙(행 단위 규칙·내용 편집·만들기
    권한)은 보지 않는다. 사람 후보는 공간 멤버, 두 상태의 user_permission에 있는 사람, 뿌리 팀 멤버(사람 수에 비례, 하위는
    훑지 않는다). 두 상태의 접근 모음이 같으면 사람마다 계산하지 않는다."""
    before = await _access_of(g.stored_lookup, block["id"])
    after = await _access_of(g.lookup, block["id"])
    if before.signature() == after.signature():
        return None
    if _widened_grant(before, after):
        return MOVE_WIDENS
    people = _People(before.space or after.space)
    candidates = set(people.members) | before.users.keys() | after.users.keys()
    for acc in (before, after):
        if acc.root_team:
            candidates |= people.team_members(acc.root_team).keys()
    locked = False
    for uid in candidates:
        b, a = RANK.get(people.role_for(before, uid), 0), RANK.get(people.role_for(after, uid), 0)
        if a > b:
            return MOVE_WIDENS
        if b >= RANK["editor"] > a:
            locked = True
    return MOVE_LOCKS_OUT if locked else None


async def move_problem(g: "TxGuard", block: dict) -> str | None:
    """옮긴 기존 블록 검사(전체 권한이 없던 사람만). 옮긴 사람 자신의 역할이 옮기기 전(저장된 상태)보다 올라가면
    MOVE_RAISES_ROLE(조상 페이지를 옮겨 권한을 얻는 길), 아니면 다른 사람의 접근 변화(move_sharing_problem).
    본문 블록만 옮기는 것은 복사·붙여 넣기와 같아 보지 않는다."""
    before = await g.stored_role(block["id"])
    if RANK.get(before, 0) >= RANK["editor"]:
        return None
    if not await has_outline_inside(g, block):
        return None
    after = await g.call_role(block["id"])
    if RANK.get(after, 0) > RANK.get(before, 0):
        return MOVE_RAISES_ROLE
    return await move_sharing_problem(g, block)


# 블록·데이터 소스 아래(하위 블록·데이터 소스·그 행)에서 공간 멤버가 아닌 사람의 user_permission(역할 none 아님)이 있는 블록.
# permissions가 배열이 아닌 레코드도 오류 없이 건너뛴다(CASE). 깊이를 행에 넣지 않아 UNION이 방문한 레코드를 다시 돌지 않는다.
_GUESTS_BELOW = text("""
WITH RECURSIVE sub(tbl, id) AS (
    SELECT tbl, id FROM records WHERE tbl IN ('block', 'collection') AND parent_id = :root
    UNION
    SELECT r.tbl, r.id FROM records r JOIN sub s ON r.parent_id = s.id
    WHERE r.tbl IN ('block', 'collection')
)
SELECT r.id FROM sub s JOIN records r ON r.tbl = s.tbl AND r.id = s.id
WHERE s.tbl = 'block' AND EXISTS (
    SELECT 1 FROM jsonb_array_elements(
        CASE WHEN jsonb_typeof(r.data -> 'permissions') = 'array' THEN r.data -> 'permissions' ELSE '[]'::jsonb END
    ) e
    WHERE e ->> 'type' = 'user_permission' AND coalesce(e ->> 'role', '') <> 'none'
      AND e ->> 'user_id' <> '' AND NOT (e ->> 'user_id' = ANY(CAST(:members AS text[])))
)
LIMIT :limit
""")
_GUESTS_BELOW_LIMIT = 50


async def moved_guests_problem(g: "TxGuard", rec: dict, table: str = "block") -> str | None:
    """게스트를 막은 곳(guests_disabled)으로 다른 팀·자리에서 옮겨 들인 블록(또는 데이터 소스)에, 자신이나 하위에 게스트 권한
    항목이 있으면 워크스페이스 소유자가 아닌 한 거절한다(공유 최종 검토 B2: 팀 페이지를 빼서 게스트를 넣고 다시 들이는 길).
    같은 팀 안의 이동은 보지 않는다(이미 있던 게스트). 하위는 저장된 상태를 질의 한 번으로 찾고(깊이 한도 없이, UNION이 (종류, ID)로 중복을
    걸러 부모 순환이 있어도 하위 크기만큼만 돈다),
    찾은 블록은 호출 안의 값으로 다시 본다(호출 안에서 게스트를 뺐으면 통과). 질의 한도까지 찾고도 모두 통과하면 엄격하게 거절한다.
    데이터 소스는 행이 그 부모 블록에서 상속하므로 부모 블록의 팀으로 본다."""
    if table == "block":
        anchor = stored_anchor = rec.get("id")
        own = rec.get("permissions")
    else:
        anchor = rec.get("parent_id")
        stored_anchor = _d(await g.stored_lookup.get("collection", rec.get("id"))).get("parent_id")
        own = None
    space = await g.get("space", rec.get("space_id"))
    final_team = await team_of_block(g.get, anchor)
    if not guests_disabled(space, final_team, g.user_id):
        return None
    stored_team = await team_of_block(g.stored_lookup.get, stored_anchor)
    if _d(final_team).get("id") == _d(stored_team).get("id"):
        return None
    if new_guest_ids(space, [], own):
        return GUESTS_MOVED_IN
    members = sorted(
        p["user_id"] for p in _l(_d(space).get("permissions"))
        if isinstance(p, dict) and p.get("type") == "user_permission" and isinstance(p.get("user_id"), str)
        and p.get("role") != "none"
    )
    rows = (await g.lookup.db.execute(_GUESTS_BELOW, {
        "root": rec["id"], "members": members, "limit": _GUESTS_BELOW_LIMIT,
    })).scalars().all()
    for bid in rows:
        b = await g.get("block", bid)
        if b and new_guest_ids(space, [], b.get("permissions")) and guests_disabled(
            space, await team_of_block(g.get, bid), g.user_id
        ):
            return GUESTS_MOVED_IN
    return GUESTS_MOVED_IN if len(rows) >= _GUESTS_BELOW_LIMIT else None
