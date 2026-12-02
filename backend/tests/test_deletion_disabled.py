"""사용자 결정(2026-12-03): 워크스페이스 삭제·계정 삭제·워크스페이스 전체 내보내기는 아무도 못 한다."""
from sqlalchemy import func, select

from app.auth.models import User
from app.records.store import get_record
from tests.db_fixtures import dbws  # noqa: F401
from tests.members_fixtures import call, mws  # noqa: F401


async def test_delete_workspace_refused(client, db, mws):
    res = await call(client, "deleteWorkspace", {"spaceId": mws["space"], "confirmName": "영업팀"})
    assert res.status_code == 403
    assert res.json()["message"] == "사내 계정과 연동되어 있어 워크스페이스와 계정은 삭제할 수 없습니다. 관리자에게 문의하세요."
    assert await get_record(db, "space", mws["space"]) is not None


async def test_delete_account_refused(client, db, mws):
    users = (await db.execute(select(func.count()).select_from(User))).scalar_one()
    res = await call(client, "deleteAccount", {"email": "hong@example.com", "confirmWorkspaceIds": [mws["space"]]})
    assert res.status_code == 403
    assert (await db.execute(select(func.count()).select_from(User))).scalar_one() == users


async def test_export_workspace_refused(client, dbws):
    res = await call(client, "exportWorkspace", {"spaceId": dbws["space"], "format": "markdown"})
    assert res.status_code == 403
    assert res.json()["message"] == "워크스페이스 전체 내보내기는 사용할 수 없습니다. 페이지별로 내보내세요."
