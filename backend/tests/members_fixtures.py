"""멤버 관리 테스트 도우미(수집 대상 아님): 계정 4개와 워크스페이스 하나를 만들어 둔다."""
import pytest

from app.auth.users import create_user
from app.records import apply as apply_module
from app.records.seed import add_member, ensure_user_records
from app.records.serverwrite import ServerWrite
from app.records.store import get_record

PASSWORD = "secret-123"


async def call(client, name, body=None, headers=None):
    return await client.post(f"/api/rpc/{name}", json=body or {}, headers=headers)


async def as_user(client, email):
    """로그아웃한 뒤 그 계정으로 로그인하고 user ID를 돌려준다."""
    await call(client, "signOut")
    client.cookies.clear()
    res = await call(client, "signInWithEmail", {"email": email, "password": PASSWORD})
    assert res.status_code == 200
    return res.json()["userId"]


async def add_now(db, space_id, user_id, role):
    """RPC 없이 바로 멤버로 넣는다(역할 준비용)."""
    from app.auth.models import User

    user = await db.get(User, user_id)
    async with ServerWrite(db) as w:
        await ensure_user_records(w.db, user)
        await add_member(w, space_id, user_id, role)


@pytest.fixture
async def mws(client, db):
    ids = {}
    for key, email, name in (
        ("u1", "hong@example.com", "홍길동"), ("u2", "kim@example.com", "김철수"),
        ("u3", "lee@example.com", "이영희"), ("u4", "park@example.com", "박민수"),
    ):
        ids[key] = (await create_user(db, email, name, PASSWORD)).id
    await as_user(client, "hong@example.com")
    res = await call(client, "createWorkspace", {"name": "영업팀"})
    space_id = res.json()["spaceId"]
    space = await get_record(db, "space", space_id)
    team = await get_record(db, "team", space["default_team_ids"][0])
    return {**ids, "space": space_id, "team": team["id"], "team_home": team["team_pages"][0]}


@pytest.fixture
def hooks(monkeypatch):
    calls: list[tuple] = []

    async def capture(changes, origin):
        calls.append((list(changes), origin))

    monkeypatch.setattr(apply_module, "_commit_hooks", [capture])
    return calls
