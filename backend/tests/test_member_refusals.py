import pytest

from tests.test_pages import call, sign_in, u1  # noqa: F401

REFUSALS = {
    "requestJoinTeam": ("팀스페이스 소유자", {"teamId": "t"}),
    "joinWorkspace": ("워크스페이스 관리자", {"spaceId": "s"}),
}


@pytest.mark.parametrize("name", sorted(REFUSALS))
async def test_refused(client, u1, name):
    await sign_in(client, "hong@example.com")
    res = await call(client, name, REFUSALS[name][1])
    assert res.status_code == 403
    assert REFUSALS[name][0] in res.json()["message"]


@pytest.mark.parametrize("name", sorted(REFUSALS))
async def test_refused_requires_login(client, name):
    assert (await call(client, name, REFUSALS[name][1])).status_code == 401
