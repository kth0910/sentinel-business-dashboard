import json

import pytest
from starlette.testclient import TestClient, WebSocketDisconnect

import app.realtime.endpoint as endpoint
from app.auth.sessions import COOKIE_NAME
from app.main import app
from tests.members_fixtures import mws  # noqa: F401


@pytest.fixture
def ws_client(monkeypatch):
    async def fake_authenticate(token):
        return "u1" if token == "good" else None

    monkeypatch.setattr(endpoint, "authenticate", fake_authenticate)
    with TestClient(app) as c:
        yield c


def test_ws_rejects_anonymous(ws_client):
    with pytest.raises(WebSocketDisconnect) as e:
        with ws_client.websocket_connect("/ws?clientId=a"):
            pass
    assert e.value.code == 4401


def test_ws_rejects_foreign_origin(ws_client):
    ws_client.cookies.set(COOKIE_NAME, "good")
    with pytest.raises(WebSocketDisconnect) as e:
        with ws_client.websocket_connect("/ws?clientId=a", headers={"Origin": "http://evil.example"}):
            pass
    assert e.value.code == 4403


def test_ws_hello_for_logged_in_user(ws_client):
    ws_client.cookies.set(COOKIE_NAME, "good")
    with ws_client.websocket_connect("/ws?clientId=a", headers={"Origin": "http://testserver"}) as ws:
        assert ws.receive_json() == {"type": "hello", "userId": "u1"}
        ws.send_json({"type": "ping", "t": 7})
        assert ws.receive_json() == {"type": "pong", "t": 7}


def test_ws_oversize_message_closes(ws_client):
    ws_client.cookies.set(COOKIE_NAME, "good")
    with ws_client.websocket_connect("/ws?clientId=a") as ws:
        ws.receive_json()
        ws.send_text("x" * (64 * 1024 + 1))
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_json()
        assert e.value.code == 1009


async def test_apply_changes_broadcast_after_commit(client, db, mws, monkeypatch, test_engine):
    # applyChanges → 커밋 뒤 훅 → 허브 방송 대기열 → DbAccess.records → 접속자에게 전송
    from sqlalchemy.ext.asyncio import async_sessionmaker

    import app.realtime.access as access_module
    from tests.test_apply_changes import apply, op, tx
    from tests.test_realtime_hub import FakeConn

    monkeypatch.setattr(access_module, "SessionLocal", async_sessionmaker(test_engine, expire_on_commit=False))
    hub = endpoint.hub
    conn = FakeConn()
    cl = await hub.connect(conn, mws["u1"], "other-tab")
    try:
        await hub.handle(cl, json.dumps({"type": "subscribe", "spaceIds": [mws["space"]]}))
        res = await apply(client, tx(op("block", mws["team_home"], ["properties", "title"], "set", [["새 제목"]], space_id=mws["space"])))
        assert res.status_code == 200, res.text
        await hub.drain()
        sent = [r for m in conn.of("records") for r in m["records"]]
        assert [r["id"] for r in sent] == [mws["team_home"]]
        assert sent[0]["value"]["properties"]["title"] == [["새 제목"]] and sent[0]["role"] != "none"
    finally:
        await hub.disconnect(cl)


def test_commit_hook_is_registered_once():
    from app.main import create_app
    from app.records import apply

    create_app()
    create_app()
    assert sum(1 for f in apply._commit_hooks if getattr(f, "__self__", None) is endpoint.hub) == 1
