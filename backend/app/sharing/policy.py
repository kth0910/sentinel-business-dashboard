"""공유 쓰기 정책: 원본 apps/server/src/policy.ts의 공유 부분(teamOfBlock, isSpaceOwner, permissionChangeProblem,
createdSharingProblem, policyProblem('invite_guest'))을 옮긴 것.

원본과 다른 점(공유 계획 결정): 웹 게시·공개 링크는 쓰지 않아 public_permission을 새로 쓰거나 넓히면 항상 거절한다
(지우기·역할 none은 허용). 옮긴 결과 옮긴 사람의 역할이 올라가는 이동은 전체 권한이 없으면 막는다(move_raises_role_problem).
옮기지 않은 것: 무료 요금제 게스트 수 제한, 제한 멤버, 게스트 초대 요청, 공개 폼.
거절 사유는 guard 기록용이라 원본 영어 그대로 둔다(화면에는 정해진 문구가 간다).
"""
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from app.records.pages import OUTLINE_TYPES
from app.records.permissions import RANK, is_space_member
from app.records.store import children_of

if TYPE_CHECKING:
    from app.records.guard import TxGuard

PUBLIC_OFF = "Public links and publishing are turned off"
GUESTS_OFF = "Members cannot invite guests to pages here. Ask an admin to send the invitation."
MOVE_RAISES_ROLE = "Only people with full access can move this page here"
# RPC가 쓰기 전에 먼저 검사할 때 화면에 보낼 문구
GUESTS_OFF_MESSAGE = "이 워크스페이스에서는 게스트를 초대할 수 없습니다. 관리자에게 부탁하세요."

def _d(v: Any) -> dict:
    return v if isinstance(v, dict) else {}


def _l(v: Any) -> list:
    return v if isinstance(v, list) else []


async def team_of_block(get: Callable[[str, Any], Awaitable[dict | None]], block_id: str | None) -> dict | None:
    """원본 teamOfBlock: 블록이 들어 있는 팀(부모 페이지·데이터베이스를 따라 200단계까지). 없으면 None."""
    cur = await get("block", block_id) if block_id else None
    for _ in range(200):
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
    for team in (await team_of_block(g.get, block.get("id")), await team_of_block(g.stored_lookup.get, block.get("id"))):
        if guests_disabled(space, team, g.user_id):
            return GUESTS_OFF
    return None


async def final_guest_problem(g: "TxGuard", stored: dict | None, final: dict) -> str | None:
    """호출 끝(finalize)의 게스트 정책: 저장된 목록에 없던 게스트가 최종 목록에 있으면 최종 자리의 팀으로 다시 본다
    (게스트를 넣고 같은 호출에서 게스트를 막는 팀 아래로 옮기지 못하게. 연산 때 검사는 그 시점·저장된 자리만 본다)."""
    space = await g.get("space", final.get("space_id"))
    if not new_guest_ids(space, _d(stored).get("permissions"), final.get("permissions")):
        return None
    return GUESTS_OFF if guests_disabled(space, await team_of_block(g.get, final.get("id")), g.user_id) else None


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


async def move_raises_role_problem(g: "TxGuard", block: dict) -> str | None:
    """옮긴 결과 옮긴 사람 자신의 역할이 옮기기 전(저장된 상태)보다 올라가면, 전체 권한이 없던 사람에게는 거절한다
    (조상 페이지를 옮겨 권한을 얻는 길). 본문 블록만 옮기는 것은 복사·붙여 넣기와 같아 보지 않는다."""
    if not await has_outline_inside(g, block):
        return None
    before = await g.stored_role(block["id"])
    if RANK.get(before, 0) >= RANK["editor"]:
        return None
    after = await g.call_role(block["id"])
    return MOVE_RAISES_ROLE if RANK.get(after, 0) > RANK.get(before, 0) else None
