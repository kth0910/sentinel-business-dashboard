"""공유 테스트 도우미(수집 대상 아님): 멤버·게스트 후보·사내 아이디 계정, 개인 페이지 P와 하위 페이지 C, 그룹 g1."""
import pytest

from app.records.store import get_record, new_id
from tests.db_fixtures import private_page, text
from tests.members_fixtures import add_now, as_user, call, hooks, mws  # noqa: F401  (mws·hooks 픽스처를 함께 쓴다)
from tests.test_apply_changes import apply, op, tx
from tests.test_company_accounts import company_user


def perm(uid: str, role: str) -> dict:
    return {"type": "user_permission", "user_id": uid, "role": role}


async def sharing(client, page_id: str):
    return await call(client, "getPageSharing", {"pageId": page_id})


async def perms_of(db, block_id: str) -> list:
    return (await get_record(db, "block", block_id)).get("permissions") or []


@pytest.fixture
async def sws(client, db, mws):
    """u2·u3 editor 멤버, u4(park@example.com) 비멤버(로그인한 적 있음), 사내 아이디 계정 park(비멤버, 아직 로그인 전).
    u1의 개인 페이지 P와 그 아래 하위 페이지 C, 그룹 g1 = {u2}. 마지막에 u1로 로그인한 상태."""
    sp = mws["space"]
    await add_now(db, sp, mws["u2"], "editor")
    await add_now(db, sp, mws["u3"], "editor")
    await db.commit()
    park = await company_user(db, "park")
    await as_user(client, "park@example.com")  # u4는 로그인한 적이 있어 lit_user가 있다
    assert (await call(client, "loadAccountData")).status_code == 200
    await as_user(client, "hong@example.com")
    p, c = await private_page(client), new_id()
    res = await apply(client, tx(
        op("block", c, [], "set", {"id": c, "type": "page", "properties": {"title": text("하위 페이지")}, "parent_id": p,
                                   "parent_table": "block", "alive": True, "space_id": sp}, space_id=sp),
        op("block", p, ["content"], "listAfter", {"id": c}, space_id=sp),
    ))
    assert res.status_code == 200, res.text
    res = await call(client, "createGroup", {"spaceId": sp, "name": "영업 1팀", "memberIds": [mws["u2"]]})
    assert res.status_code == 200, res.text
    return {**mws, "park": park, "P": p, "C": c, "g1": res.json()["group"]["id"]}
