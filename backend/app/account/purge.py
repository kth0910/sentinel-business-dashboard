"""워크스페이스 데이터를 영구히 지운다(원본 deleteWorkspace는 표시만 한다 — 계획 문서의 결정 참고).

`purge_space`는 `ServerWrite` 안(전역 쓰기 잠금, 한 트랜잭션)에서 멤버를 모두 떼어 낸 뒤에 부른다. 레코드에 딸린
표의 줄을 먼저 지우고(레코드 줄과 이어서 찾으므로) 마지막에 레코드 줄을 지운다. 지운 레코드는 방송하지 않는다:
열린 화면은 멤버를 떼어 낼 때 방송한 죽은 `space_view`로 사이드바에서 공간을 뺀다.
예약 작업(`scheduled_jobs`)과 `reminder_log`는 남긴다: 실행 때 블록이 없으면 건너뛴다.
새 표에 공간의 줄을 저장하는 기능을 더하면 여기에도 지우는 줄을 더해야 한다.
"""
from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.automations.model import automation_runs
from app.databases.rowdefaults import auto_increment_counters
from app.files.purge import delete_space_refs, delete_unreferenced_files, delete_user_refs
from app.history.store import page_activity, page_snapshots, page_views, snapshot_bookmarks
from app.members.team_invite import team_invite_links
from app.notifications.requests import access_requests
from app.records.store import TABLES, block_links, changes, records, search_index
from app.templates.gallery import template_adds


def _ids(table: str, space_id: str):
    return select(records.c.id).where(records.c.tbl == table, records.c.space_id == space_id)


async def purge_space(db: AsyncSession, space_id: str) -> list[str]:
    """그 공간의 모든 줄을 지우고, 줄을 지운 파일 ID(커밋 뒤 디스크에서 지울 것)를 돌려준다."""
    referenced = await delete_space_refs(db, space_id)
    blocks = _ids("block", space_id)
    await db.execute(delete(search_index).where(search_index.c.space_id == space_id))
    await db.execute(delete(search_index).where(search_index.c.block_id.in_(blocks)))
    await db.execute(delete(block_links).where(block_links.c.block_id.in_(blocks)))
    await db.execute(delete(block_links).where(block_links.c.target_id.in_(blocks)))
    # 페이지 기록(기록·휴지통 계획): space_id가 빈 줄도 있어 페이지 ID로도 지운다
    snaps = select(page_snapshots.c.id).where(
        or_(page_snapshots.c.space_id == space_id, page_snapshots.c.page_id.in_(blocks))
    )
    await db.execute(delete(snapshot_bookmarks).where(snapshot_bookmarks.c.snapshot_id.in_(snaps)))
    for table in (page_snapshots, page_activity, page_views):
        await db.execute(delete(table).where(or_(table.c.space_id == space_id, table.c.page_id.in_(blocks))))
    await db.execute(delete(team_invite_links).where(team_invite_links.c.team_id.in_(_ids("team", space_id))))
    await db.execute(
        delete(auto_increment_counters).where(auto_increment_counters.c.collection_id.in_(_ids("collection", space_id)))
    )
    await db.execute(delete(access_requests).where(access_requests.c.space_id == space_id))
    # 자동화 실행 기록·템플릿 추가 기록(템플릿·자동화 계획). 템플릿 평가는 공간에 딸리지 않아 남긴다
    await db.execute(delete(automation_runs).where(automation_runs.c.automation_id.in_(_ids("automation", space_id))))
    await db.execute(delete(template_adds).where(template_adds.c.space_id == space_id))
    await db.execute(delete(changes).where(changes.c.space_id == space_id))
    for table in TABLES:
        cond = records.c.space_id == space_id
        if table == "space":
            cond = or_(cond, records.c.id == space_id)
        await db.execute(delete(records).where(records.c.tbl == table, cond))
    return await delete_unreferenced_files(db, referenced, space_id=space_id)


# 한 사람만 보는 기록 레코드(본문의 user_id가 그 사람)
OWN_RECORD_TABLES = ("notification", "page_visit", "follow")


async def purge_user_records(db: AsyncSession, user_id: str) -> list[str]:
    """지운 계정의 개인 기록을 지운다: 알림·방문 기록·팔로우, user_root·user_settings, 본인 space_view,
    처리 전 접근 요청, 그리고 계정 레코드(`lit_user` 포함)의 파일 참조. `lit_user`는 옛 페이지·댓글의 작성자
    표시에 쓰이므로 남긴다(익명화는 부르는 쪽이 먼저 한다). 줄을 지운 파일 ID(커밋 뒤 디스크에서 지울 것)를 돌려준다."""
    referenced = await delete_user_refs(db, user_id)
    for table in OWN_RECORD_TABLES:
        await db.execute(delete(records).where(records.c.tbl == table, records.c.data["user_id"].astext == user_id))
    await db.execute(delete(records).where(records.c.tbl.in_(("user_root", "user_settings")), records.c.id == user_id))
    await db.execute(delete(records).where(records.c.tbl == "space_view", records.c.parent_id == user_id))
    await db.execute(
        delete(access_requests).where(access_requests.c.requester_id == user_id, access_requests.c.status == "pending")
    )
    # 한 사람만 보는 기록: 버전 이름 붙이기·조회 기록. 편집 활동(page_activity)은 페이지 기록이라 남긴다
    await db.execute(delete(snapshot_bookmarks).where(snapshot_bookmarks.c.user_id == user_id))
    await db.execute(delete(page_views).where(page_views.c.user_id == user_id))
    return await delete_unreferenced_files(db, referenced)
