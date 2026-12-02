"""레코드 권한 계산: 원본 frontend/packages/shared/src/permissions.ts의 effectiveRole과
litpage-ref/apps/server/src/records.ts의 recordRole을 옮긴 것.

웹 게시·공개 링크(public_permission)는 쓰지 않아 아무 권한도 주지 않는다(공유 계획 결정).
아직 옮기지 않은 것(해당 기능을 만들 때 추가): 제한 멤버(restricted_member), 데모 모드, 에이전트(workflow는 항상 none),
principalResolvers. 데이터베이스 규칙(행 단위 규칙·내용 편집·만들기 권한)은
app.databases.access가 effective_role·record_role 안에서 더한다.
"""
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.records.store import get_record, get_records

# content_only_editor = 데이터베이스의 "내용 편집 가능"(행은 편집, 보기·스키마는 못 바꿈)
RANK: dict[str, float] = {
    "none": 0, "reader": 1, "comment_only": 2, "content_only_editor": 2.5,
    "read_and_write": 3, "editor": 4, "membership_admin": 5, "owner": 6,
}

# 워크스페이스 멤버에게 줄 수 있는 역할(원본 MEMBER_ROLES)
WORKSPACE_ROLES: tuple[str, ...] = ("owner", "membership_admin", "editor")

# 팀 설정으로 고를 수 있는 페이지 역할
PAGE_ROLES = frozenset({"editor", "read_and_write", "comment_only", "reader", "none"})

# 부모를 따라 올라가는 최대 블록 수(원본과 같음, 순환·과도한 깊이 방지)
MAX_WALK = 2000


def _rank(role: Any) -> float:
    return RANK.get(role, 0) if isinstance(role, str) else 0


def max_role(a: str, b: str) -> str:
    return a if _rank(a) >= _rank(b) else b


def role_at_least(role: str | None, minimum: str) -> bool:
    return _rank(role or "none") >= _rank(minimum)


def _perms(rec: dict | None) -> list:
    p = rec.get("permissions") if rec else None
    return p if isinstance(p, list) else []


def _user_perms(space: dict | None, user_id: str):
    for p in _perms(space):
        if isinstance(p, dict) and p.get("type") == "user_permission" and p.get("user_id") == user_id:
            yield p


def space_role_for(space: dict | None, user_id: str) -> str:
    """공간 권한에서 나오는 페이지 역할. owner·membership_admin도 페이지에서는 editor다."""
    role = "none"
    for p in _user_perms(space, user_id):
        r = p.get("role")
        role = max_role(role, "editor" if r in ("owner", "membership_admin") else r)
    return role


def is_space_member(space: dict | None, user_id: str) -> bool:
    return any(p.get("role") != "none" for p in _user_perms(space, user_id))


def is_space_admin(space: dict | None, user_id: str) -> bool:
    return any(p.get("role") in ("owner", "membership_admin") for p in _user_perms(space, user_id))


def _team_access_type(team: dict | None) -> str:
    settings = (team or {}).get("settings")
    t = settings.get("type") if isinstance(settings, dict) else None
    return t if t in ("closed", "private") else "open"


def group_ids_of(space: dict | None, user_id: str | None) -> list[str]:
    """원본 groupIdsOf: user_id가 속한 워크스페이스 그룹 id들(space.settings.groups)."""
    if not isinstance(space, dict) or not user_id:
        return []
    settings = space.get("settings")
    groups = settings.get("groups") if isinstance(settings, dict) else None
    out: list[str] = []
    for g in groups if isinstance(groups, list) else []:
        if isinstance(g, dict) and g.get("id") and isinstance(g.get("member_ids"), list) and user_id in g["member_ids"]:
            out.append(g["id"])
    return out


def team_membership(team: dict | None, user_id: str | None) -> dict | None:
    if not user_id or not team or not isinstance(team.get("membership"), list):
        return None
    for m in team["membership"]:
        if isinstance(m, dict) and m.get("user_id") == user_id:
            return m
    return None


def team_visible_to(team: dict | None, space: dict | None, user_id: str | None) -> bool:
    """사람이 이 팀을 볼 수 있는가(원본 teamVisibleTo, 제한 멤버 줄은 뺀다). private 팀은 팀 멤버와 관리자만."""
    if not team or not user_id or team.get("alive") is False or not is_space_member(space, user_id):
        return False
    if team_membership(team, user_id):
        return True
    return _team_access_type(team) != "private" or is_space_admin(space, user_id)


def team_page_role(team: dict | None, user_id: str | None, space_member: bool) -> str:
    """팀 자체로 얻는 팀 직속 페이지 역할(페이지를 따로 공유한 것은 빼고).

    팀 소유자는 editor, 팀 멤버는 settings.default_page_role(기본 editor). 팀 밖 공간 멤버는 open 팀에서만
    settings.workspace_page_role(기본 read_and_write)을 받는다.
    """
    if not team or not user_id:
        return "none"
    settings = team.get("settings") if isinstance(team.get("settings"), dict) else {}
    m = team_membership(team, user_id)
    if m:
        if m.get("role") == "owner":
            return "editor"
        r = settings.get("default_page_role")
        return r if r in PAGE_ROLES else "editor"
    if not space_member or team.get("archived_by") or _team_access_type(team) != "open":
        return "none"
    r = settings.get("workspace_page_role")
    return r if r in PAGE_ROLES else "read_and_write"


class Lookup:
    """권한 계산이 레코드를 읽는 유일한 통로. 한 요청 안에서 읽은 레코드(없는 것 포함)를 기억한다.

    override(table, rec)는 아직 저장하지 않은 값을 덮어써서, 이후 읽기가 그 값을 보게 한다
    (applyChanges가 호출 안에서 바뀐 상태로 권한을 검사할 때 쓴다).
    """

    def __init__(self, db: AsyncSession):
        self.db = db
        self._cache: dict[tuple[str, str], dict | None] = {}
        # 한 요청 안에서만 쓰는 계산 결과 기억(이번 계획의 모든 캐시는 여기에). 레코드를 덮어쓰면 비운다.
        self.memo: dict[Any, Any] = {}

    async def get(self, table: str, id: str | None) -> dict | None:
        if not isinstance(id, str) or not id:
            return None
        key = (table, id)
        if key not in self._cache:
            self._cache[key] = await get_record(self.db, table, id)
        return self._cache[key]

    async def get_many(self, table: str, ids: list[str]) -> dict[str, dict | None]:
        """여러 레코드를 한 번에(기억하지 못한 것만 DB 조회 한 번). get과 같은 값을 돌려준다: override한 값이 우선,
        없는 레코드는 None."""
        wanted = [i for i in dict.fromkeys(ids) if isinstance(i, str) and i]
        missing = [i for i in wanted if (table, i) not in self._cache]
        if missing:
            found = await get_records(self.db, table, missing)
            for i in missing:
                self._cache[(table, i)] = found.get(i)
        return {i: self._cache[(table, i)] for i in wanted}

    def override(self, table: str, rec: dict) -> None:
        self._cache[(table, rec["id"])] = rec
        self.memo.clear()

    async def block(self, id: str | None) -> dict | None:
        return await self.get("block", id)

    async def space(self, id: str | None) -> dict | None:
        return await self.get("space", id)

    async def team(self, id: str | None) -> dict | None:
        return await self.get("team", id)

    async def collection(self, id: str | None) -> dict | None:
        return await self.get("collection", id)


async def _roles_from(lookup: Lookup, perms: Any, user_id: str, member: bool, space: dict | None) -> str | None:
    """블록 하나의 명시적 권한 목록에서 나오는 역할(원본 rolesFrom). 해당하는 항목이 없으면 None."""
    if not isinstance(perms, list) or not perms:
        return None
    role = "none"
    explicit = False
    groups: list[str] | None = None
    for p in perms:
        if not isinstance(p, dict):
            continue
        kind = p.get("type")
        if kind == "user_permission" and user_id and p.get("user_id") == user_id:
            role, explicit = max_role(role, p.get("role")), True
        elif kind == "group_permission" and member and p.get("group_id"):
            # 그룹 공유: 그 페이지 워크스페이스의 멤버인 동안만
            if groups is None:
                groups = group_ids_of(space, user_id)
            if p["group_id"] in groups:
                role, explicit = max_role(role, p.get("role")), True
        elif kind == "team_permission" and member and p.get("team_id"):
            # 팀 멤버에게 준 권한(팀 상속을 끊은 페이지에 기록된다)
            if team_membership(await lookup.team(p["team_id"]), user_id):
                role, explicit = max_role(role, p.get("role")), True
        elif kind == "space_permission" and member:
            # "<워크스페이스>의 모든 사람"
            role, explicit = max_role(role, p.get("role")), True
        # public_permission은 무시한다: 웹 게시·공개 링크는 쓰지 않는다(공유 계획 결정)
    return role if explicit else None


async def effective_role(lookup: Lookup, block_id: str, user_id: str | None) -> str:
    """블록 `block_id`에 대한 `user_id`의 실제 역할.

    - 조상들의 명시적 권한은 합쳐진다(공유는 아래로 상속되고 더해진다). 다만 부모와 공유를 끊은
      페이지(permissions_unlinked)에서 멈춘다.
    - 비공개 페이지(공간 직속, user_permission만)는 목록에 있는 사람만 본다.
    - 공간 직속 페이지는 권한이 없으면 멤버의 공간 역할로, 팀 직속 페이지는 팀 멤버십으로 정한다.
    """
    role = "none"
    cur = await lookup.block(block_id)
    seen: set[str] = set()
    while cur and cur.get("id") not in seen and len(seen) < MAX_WALK:
        seen.add(cur.get("id"))
        space = await lookup.space(cur.get("space_id"))
        member = bool(user_id) and is_space_member(space, user_id)
        r = await _roles_from(lookup, cur.get("permissions"), user_id or "", member, space)
        if r:
            role = max_role(role, r)
        if cur.get("permissions_unlinked"):
            break
        parent_table = cur.get("parent_table")
        if parent_table == "space":
            if not _perms(cur) and user_id and member:
                role = max_role(role, space_role_for(space, user_id))
            break
        if parent_table == "team":
            role = max_role(role, team_page_role(await lookup.team(cur.get("parent_id")), user_id, member))
            break
        if parent_table == "collection":
            # 데이터베이스 행은 데이터베이스 블록에서 상속한다(collection의 부모가 그 블록)
            col = await lookup.collection(cur.get("parent_id"))
            cur = await lookup.block(col.get("parent_id")) if col else None
            continue
        if parent_table == "block":
            cur = await lookup.block(cur.get("parent_id"))
            continue
        break
    # 데이터베이스 규칙(행 단위 규칙, 내용 편집 가능, 만들기만 가능)은 반복문이 정한 역할을 올리기만 한다
    from app.databases.access import database_role_extension  # 순환 import: records.permissions → databases.access

    return await database_role_extension(lookup, block_id, user_id, role)


async def _block_role(lookup: Lookup, block_id: Any, user_id: str | None) -> str:
    return await effective_role(lookup, block_id, user_id) if isinstance(block_id, str) and block_id else "none"


async def _discussion_role(lookup: Lookup, d: dict, user_id: str | None) -> str:
    """토론의 역할: 붙은 블록의 역할. 데이터베이스 속성 값에 달린 토론은 그 값을 볼 수 없는 사람에게 none."""
    role = await _block_role(lookup, d.get("parent_id"), user_id)
    if role != "none" and d.get("property_id"):
        from app.databases.propaccess import property_thread_visible  # 순환 import: records.permissions → databases.propaccess

        if not await property_thread_visible(lookup, d, user_id):
            return "none"
    return role


async def record_role(lookup: Lookup, table: str, rec: dict | None, user_id: str | None) -> str:
    """아무 레코드에 대한 사용자의 역할(레코드 맵에 넣을지, 쓰기를 허락할지 정할 때 쓴다)."""
    if not rec:
        return "none"
    match table:
        case "block":
            return await _block_role(lookup, rec.get("id"), user_id)
        case "collection":
            # 데이터베이스 블록의 역할, 블록은 못 열어도 열 수 있는 행이 있으면 reader
            from app.databases.access import collection_role  # 순환 import: records.permissions → databases.access

            return await collection_role(lookup, rec, user_id)
        case "collection_view":
            return await _block_role(lookup, rec.get("parent_id"), user_id)
        case "discussion":
            return await _discussion_role(lookup, rec, user_id)
        case "comment":
            d = await lookup.get("discussion", rec.get("parent_id"))
            return await _discussion_role(lookup, d, user_id) if d else "none"
        case "space":
            if not user_id:
                return "none"
            if is_space_admin(rec, user_id):
                return "editor"
            return "read_and_write" if is_space_member(rec, user_id) else "none"
        case "team":
            sp = await lookup.space(rec.get("space_id"))
            if not user_id or not is_space_member(sp, user_id):
                return "none"
            admin = is_space_admin(sp, user_id)
            m = team_membership(rec, user_id)
            # private 팀은 팀 밖 공간 멤버에게 보이지 않는다
            settings = rec.get("settings") if isinstance(rec.get("settings"), dict) else {}
            if settings.get("type") == "private" and not m and not admin:
                return "none"
            return "editor" if (m and m.get("role") == "owner") or admin else "read_and_write"
        case "space_view":
            return "editor" if user_id and rec.get("parent_id") == user_id else "none"
        case "lit_user":
            if user_id and rec.get("id") == user_id:
                return "editor"
            return "reader" if user_id else "none"
        case "user_root" | "user_settings":
            return "editor" if user_id and rec.get("id") == user_id else "none"
        case "notification" | "page_visit" | "follow":
            # 알림, 누가 어떤 페이지를 방문·팔로우하는지는 본인만 본다
            return "editor" if user_id and rec.get("user_id") == user_id else "none"
        case "automation":
            # 데이터베이스 자동화는 그 데이터베이스를 여는 사람 모두에게 보인다(편집은 API가 따로 검사)
            if rec.get("parent_table") != "collection":
                return "none"
            c = await lookup.collection(rec.get("parent_id"))
            return await _block_role(lookup, c.get("parent_id"), user_id) if c else "none"
        case _:
            # workflow(에이전트)는 아직 없다
            return "none"
