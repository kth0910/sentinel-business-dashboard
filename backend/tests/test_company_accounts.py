"""사내 아이디 계정(2차 변경 최종): 계정 이메일은 `<아이디>@<회사 도메인>`, 초대는 사내 아이디 또는 이메일."""

import pytest

from app.auth.providers import Identity
from app.auth.users import (
    COMPANY_SOURCE, company_email, create_user, find_company_user, find_user_by_login, login_to_email, provision_external_user,
)
from app.records.store import get_record
from tests.members_fixtures import add_now, as_user, call, mws  # noqa: F401

DOMAIN = "coolcheck.co.kr"


async def company_user(db, company_id: str) -> str:
    user = await create_user(
        db, company_email(company_id, DOMAIN), company_id, None, auth_source=COMPANY_SOURCE, external_id=company_id.lower()
    )
    return user.id


def members_of(space) -> set[str]:
    return {p["user_id"] for p in space["permissions"] if p.get("type") == "user_permission" and p.get("role") != "none"}


def test_company_email_and_login_mapping():
    assert company_email(" Park ", DOMAIN) == "park@coolcheck.co.kr"
    assert company_email("park", "@CoolCheck.CO.KR") == "park@coolcheck.co.kr"
    assert login_to_email("PARK", DOMAIN) == "park@coolcheck.co.kr"
    assert login_to_email(" Kim@Example.COM ", DOMAIN) == "kim@example.com"


async def test_find_user_by_login(db):
    park = await company_user(db, "park")
    kim = (await create_user(db, "kim@coolcheck.co.kr", "김철수", "pw-12345678")).id  # 관리자가 만든 로컬 계정
    assert (await find_user_by_login(db, "PARK", DOMAIN)).id == park
    assert (await find_user_by_login(db, "park@coolcheck.co.kr", DOMAIN)).id == park
    assert (await find_user_by_login(db, "kim", DOMAIN)).id == kim  # 아직 로그인 전이어도 아이디로 찾는다
    assert await find_user_by_login(db, "ghost", DOMAIN) is None
    assert await find_user_by_login(db, " ", DOMAIN) is None
    assert (await find_company_user(db, "PARK")).id == park
    assert await find_company_user(db, "") is None


async def test_provision_links_once_and_refuses_other_company_id(db):
    existing = (await create_user(db, "kim@coolcheck.co.kr", "김철수", "pw-12345678")).id
    ident = Identity(email="kim@coolcheck.co.kr", name="kim", external_id="kim")
    linked = await provision_external_user(db, ident, COMPANY_SOURCE, link_existing=True)
    assert linked.id == existing and linked.auth_source == COMPANY_SOURCE and linked.external_id == "kim"
    again = await provision_external_user(db, ident, COMPANY_SOURCE, link_existing=True)
    assert again.id == existing
    other = Identity(email="kim@coolcheck.co.kr", name="kim2", external_id="kim2")
    with pytest.raises(ValueError):
        await provision_external_user(db, other, COMPANY_SOURCE, link_existing=True)


async def test_provision_without_link_flag_still_refuses_other_source(db):
    await create_user(db, "kim@coolcheck.co.kr", "김철수", "pw-12345678")
    with pytest.raises(ValueError):
        await provision_external_user(db, Identity(email="kim@coolcheck.co.kr", name="x", external_id="kim"), COMPANY_SOURCE)


# ── 아이디로 초대 ───────────────────────────────────────────────


async def test_invite_by_company_id_or_email(client, db, mws):
    park = await company_user(db, "Park")
    choi = await company_user(db, "choi")
    body = {"spaceId": mws["space"], "emails": [" PARK ", "choi@coolcheck.co.kr", "kim@example.com"], "role": "editor"}
    res = await call(client, "inviteMembers", body)
    assert res.status_code == 200 and res.json() == {"userIds": [park, choi, mws["u2"]]}
    assert {park, choi, mws["u2"]} <= members_of(await get_record(db, "space", mws["space"]))


async def test_invite_by_id_finds_admin_created_company_email_account(client, db, mws):
    lee = (await create_user(db, "lee@coolcheck.co.kr", "이순신", "pw-12345678")).id
    res = await call(client, "inviteMembers", {"spaceId": mws["space"], "emails": ["lee"]})
    assert res.json() == {"userIds": [lee]}


async def test_invite_same_person_by_id_and_email_once(client, db, mws):
    park = await company_user(db, "park")
    res = await call(client, "inviteMembers", {"spaceId": mws["space"], "emails": ["park", "park@coolcheck.co.kr"]})
    assert res.json() == {"userIds": [park]}


async def test_invite_unknown_company_id(client, db, mws):
    res = await call(client, "inviteMembers", {"spaceId": mws["space"], "emails": ["kim@example.com", "ghost"]})
    assert res.status_code == 400
    assert res.json()["message"] == "등록되지 않은 아이디 또는 이메일입니다: ghost"
    assert mws["u2"] not in members_of(await get_record(db, "space", mws["space"]))


async def test_local_example_account_is_not_found_by_id(client, db, mws):
    # kim@example.com은 회사 도메인이 아니므로 아이디 "kim"(= kim@coolcheck.co.kr)으로는 찾지 않는다
    res = await call(client, "inviteMembers", {"spaceId": mws["space"], "emails": ["kim"]})
    assert res.status_code == 400


async def test_lookup_invitees_by_company_id(client, db, mws):
    await company_user(db, "park")
    res = await call(client, "lookupInvitees", {"spaceId": mws["space"], "emails": ["PARK", "ghost", "bad id"]})
    assert res.json() == {"invitees": [{"email": "park", "name": "park"}, {"email": "ghost"}]}


async def test_request_members_by_company_id(client, db, mws):
    park = await company_user(db, "park")
    await add_now(db, mws["space"], mws["u2"], "editor")
    await as_user(client, "kim@example.com")
    assert (await call(client, "requestMembers", {"spaceId": mws["space"], "emails": ["park"]})).status_code == 200
    await as_user(client, "hong@example.com")
    req = (await get_record(db, "space", mws["space"]))["settings"]["member_requests"][0]
    assert req["emails"] == ["park"]
    res = await call(client, "resolveMemberRequest", {"spaceId": mws["space"], "requestId": req["id"], "approve": True})
    assert res.status_code == 200
    assert park in members_of(await get_record(db, "space", mws["space"]))
