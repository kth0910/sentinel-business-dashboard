"""설정 › 계정 › 기기: 세션 목록, 다른 기기 로그아웃, 세션 하나 끝내기(원본 workspace.ts)."""
from app.account.sessions import session_id, token_hash
from app.auth.users import create_user
from app.realtime.endpoint import hub
from tests.members_fixtures import PASSWORD, call


async def _login(client, email: str) -> str:
    """새로 로그인하고 그 세션 토큰(쿠키 값)을 돌려준다. 이전 쿠키는 버린다(세션은 서버에 남는다)."""
    client.cookies.clear()
    res = await call(client, "signInWithEmail", {"email": email, "password": PASSWORD})
    assert res.status_code == 200, res.text
    return client.cookies.get("lit_session")


def _use(client, token: str) -> None:
    client.cookies.clear()
    client.cookies.set("lit_session", token)


async def _users(db):
    a = await create_user(db, "hong@example.com", "홍길동", PASSWORD)
    b = await create_user(db, "kim@example.com", "김철수", PASSWORD)
    return a.id, b.id


async def test_sessions_list_shape(client, db):
    await _users(db)
    t1 = await _login(client, "hong@example.com")
    t2 = await _login(client, "hong@example.com")
    t3 = await _login(client, "hong@example.com")
    await _login(client, "kim@example.com")  # 다른 사람 세션은 목록에 없다
    _use(client, t3)
    res = await call(client, "getMySessions")
    assert res.status_code == 200
    sessions = res.json()["sessions"]
    assert len(sessions) == 3
    assert [s["current"] for s in sessions].count(True) == 1
    for s in sessions:
        assert set(s) == {"id", "createdTime", "current"}
        assert isinstance(s["createdTime"], int) and s["createdTime"] > 0
        assert len(s["id"]) == 24
    # 토큰은 응답 어디에도 없다
    for token in (t1, t2, t3):
        assert token not in res.text
    # 최근 것부터
    times = [s["createdTime"] for s in sessions]
    assert times == sorted(times, reverse=True)


async def test_logout_other_sessions(client, db):
    await _users(db)
    t1 = await _login(client, "hong@example.com")
    t2 = await _login(client, "hong@example.com")
    t_kim = await _login(client, "kim@example.com")
    t3 = await _login(client, "hong@example.com")
    res = await call(client, "logoutOtherSessions")
    assert res.status_code == 200
    assert res.json() == {"count": 2}
    assert (await call(client, "loadAccountData")).status_code == 200
    for token in (t1, t2):
        _use(client, token)
        assert (await call(client, "loadAccountData")).status_code == 401
    _use(client, t_kim)  # 다른 사람 세션은 그대로
    assert (await call(client, "loadAccountData")).status_code == 200
    _use(client, t3)
    assert len((await call(client, "getMySessions")).json()["sessions"]) == 1


async def test_revoke_session(client, db):
    await _users(db)
    t1 = await _login(client, "hong@example.com")
    t2 = await _login(client, "hong@example.com")
    sessions = (await call(client, "getMySessions")).json()["sessions"]
    other = next(s for s in sessions if not s["current"])
    current = next(s for s in sessions if s["current"])
    # 지금 쓰는 세션은 로그아웃으로 끝낸다
    res = await call(client, "revokeSession", {"id": current["id"]})
    assert res.status_code == 400
    assert "로그아웃" in res.json()["message"]
    res = await call(client, "revokeSession", {"id": other["id"]})
    assert res.status_code == 200 and res.json() == {}
    _use(client, t1)
    assert (await call(client, "loadAccountData")).status_code == 401
    _use(client, t2)
    assert (await call(client, "loadAccountData")).status_code == 200
    # 이미 끝낸 세션, 모양이 틀린 ID
    assert (await call(client, "revokeSession", {"id": other["id"]})).status_code == 404
    assert (await call(client, "revokeSession", {"id": None})).status_code == 404
    assert (await call(client, "revokeSession", {"id": ""})).status_code == 404


async def test_revoke_other_users_session_404(client, db):
    await _users(db)
    await _login(client, "kim@example.com")
    kim_id = (await call(client, "getMySessions")).json()["sessions"][0]["id"]
    t_kim = client.cookies.get("lit_session")
    await _login(client, "hong@example.com")
    res = await call(client, "revokeSession", {"id": kim_id})
    assert res.status_code == 404
    _use(client, t_kim)
    assert (await call(client, "loadAccountData")).status_code == 200


async def test_sessions_need_login(client, db):
    for name in ("getMySessions", "logoutOtherSessions", "revokeSession"):
        res = await call(client, name, {"id": "x"})
        assert res.status_code == 401, name


class Socket:
    """허브에 붙이는 가짜 실시간 연결(닫혔는지만 본다). 다른 계정 테스트도 쓴다."""

    def __init__(self):
        self.closed = False

    async def send_text(self, data: str) -> None:
        pass

    async def close(self) -> None:
        self.closed = True


async def connect_sockets(pairs):
    """(user_id, 세션 토큰)마다 앱 허브에 연결 하나를 붙이고 허브 클라이언트 목록을 돌려준다."""
    out = []
    for uid, token in pairs:
        out.append(await hub.connect(Socket(), uid, "c", session=token_hash(token)))
    return out


async def disconnect_all(clients):
    for cl in clients:
        await hub.disconnect(cl)


async def test_ended_sessions_close_realtime_connections(client, db):
    hong, kim = await _users(db)
    t1 = await _login(client, "hong@example.com")
    t2 = await _login(client, "hong@example.com")
    t_kim = await _login(client, "kim@example.com")
    t3 = await _login(client, "hong@example.com")
    conns = await connect_sockets([(hong, t1), (hong, t2), (kim, t_kim), (hong, t3)])
    try:
        # 세션 하나 끝내기: 그 세션의 연결만 닫힌다
        res = await call(client, "revokeSession", {"id": session_id(token_hash(t1))})
        assert res.status_code == 200
        assert [cl.open for cl in conns] == [False, True, True, True]
        # 다른 기기 로그아웃: 지금 세션과 다른 사람의 연결은 남는다
        assert (await call(client, "logoutOtherSessions")).status_code == 200
        assert [cl.open for cl in conns] == [False, False, True, True]
    finally:
        await disconnect_all(conns)
