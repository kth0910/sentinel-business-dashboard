"""팀 멤버가 바뀌면 그 사람들의 사이드바(space_view.joined_teams)를 맞춘다.

화면은 스스로 들어가기·나가기 때 자기 space_view를 같이 고치지만, 다른 사람을 더하거나 빼는 경우(소유자의 멤버 관리,
새 팀을 멤버와 함께 만들기)에는 그 사람의 사이드바를 서버가 고쳐야 한다. 행위자 본인은 화면이 직접 고치므로 건너뛴다.
"""
from typing import TYPE_CHECKING

from app.records.permissions import Lookup
from app.records.seed import space_view_of

if TYPE_CHECKING:
    from app.records.apply import Change


def _member_ids(team: dict | None) -> set[str]:
    return {
        m["user_id"] for m in (team or {}).get("membership") or []
        if isinstance(m, dict) and isinstance(m.get("user_id"), str)
    }


async def team_sidebar_changes(
    lookup: Lookup, actor_id: str, changed: "dict[str, Change]", stored: dict[str, dict | None],
) -> "list[Change]":
    """`changed`의 팀마다 저장된 값과 최종 값의 멤버를 비교해, 들어온 사람의 joined_teams 끝에 팀을 붙이고 빠진 사람에서 뺀
    space_view 변경을 돌려준다(저장은 apply가 한다). 같은 사람의 space_view는 한 번만 고친다."""
    from app.records.apply import Change

    views: dict[str, dict] = {}
    for key, ch in changed.items():
        if ch.table != "team":
            continue
        team = ch.record
        space_id = team.get("space_id")
        if not space_id or team.get("alive") is False:
            continue
        before, after = _member_ids(stored.get(key)), _member_ids(team)
        for uid in sorted(after - before):
            await _touch(lookup, views, actor_id, uid, space_id, lambda jt: jt if team["id"] in jt else [*jt, team["id"]])
        for uid in sorted(before - after):
            await _touch(lookup, views, actor_id, uid, space_id, lambda jt: [t for t in jt if t != team["id"]])
    return [Change("space_view", sv, sv.get("space_id")) for sv in views.values()]


async def _touch(lookup: Lookup, views: dict[str, dict], actor_id: str, uid: str, space_id: str, edit) -> None:
    if uid == actor_id:
        return
    sv = next((v for v in views.values() if v.get("parent_id") == uid and v.get("space_id") == space_id), None)
    if sv is None:
        found = await space_view_of(lookup.db, uid, space_id)
        if found is None:
            return
        # 호출 안에서 이미 바뀐 값이 있으면 그것을 기준으로 한다
        sv = dict(await lookup.get("space_view", found["id"]) or found)
    joined = [t for t in sv.get("joined_teams") or [] if isinstance(t, str)]
    new = edit(joined)
    if new == joined:
        return
    views[sv["id"]] = {**sv, "joined_teams": new}
