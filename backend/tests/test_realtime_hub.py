import asyncio
import json

import pytest

from app.realtime.hub import Hub
from app.records.apply import Change


class FakeConn:
    def __init__(self):
        self.sent: list[dict] = []

    async def send_text(self, data: str) -> None:
        self.sent.append(json.loads(data))

    def of(self, kind: str) -> list[dict]:
        return [m for m in self.sent if m["type"] == kind]


class FakeAccess:
    """members: {space_id: {user_ids}}, roles: {(user_id, record_id): role}, pages: {user_id: {page_ids}}"""

    def __init__(self, members=None, roles=None, pages=None):
        self.members = members or {}
        self.roles = roles or {}
        self.pages = pages or {}
        self.page_calls: list[tuple[str, str]] = []

    async def space(self, space_id, user_id):
        return user_id in self.members.get(space_id, set())

    async def page(self, page_id, user_id):
        self.page_calls.append((page_id, user_id))
        return page_id in self.pages.get(user_id, set())

    async def records(self, changes, user_id):
        out = []
        for ch in changes:
            rec = ch.record
            role = self.roles.get((user_id, rec["id"]), "reader")
            if role != "none":
                out.append({"table": ch.table, "id": rec.get("id"), "version": rec.get("version"), "value": rec, "role": role})
        return out


async def until(cond, timeout=1.0):
    """cond()가 참이 될 때까지 이벤트 루프를 돌린다(drain을 쓸 수 없는 멈춘 클라이언트 테스트용)."""
    async def wait():
        while not cond():
            await asyncio.sleep(0)

    await asyncio.wait_for(wait(), timeout)


def block(id: str, space: str = "s1", **extra) -> Change:
    return Change("block", {"id": id, "version": 3, "space_id": space, **extra}, space)


async def join(hub: Hub, user_id: str, client_id: str = "c"):
    conn = FakeConn()
    client = await hub.connect(conn, user_id, client_id)
    return conn, client


async def test_hello_on_connect():
    hub = Hub(FakeAccess())
    conn, _ = await join(hub, "u1")
    await hub.drain()
    assert conn.sent == [{"type": "hello", "userId": "u1"}]


async def test_ping_pong():
    hub = Hub(FakeAccess())
    conn, client = await join(hub, "u1")
    await hub.handle(client, json.dumps({"type": "ping", "t": 123}))
    await hub.handle(client, json.dumps({"type": "ping"}))
    await hub.handle(client, "not json")
    await hub.drain()
    assert conn.of("pong") == [{"type": "pong", "t": 123}, {"type": "pong", "t": None}]


async def test_subscribe_filters_non_member_spaces():
    hub = Hub(FakeAccess(members={"s1": {"u1"}, "s2": {"u2"}}))
    _, client = await join(hub, "u1")
    await hub.handle(client, json.dumps({"type": "subscribe", "spaceIds": ["s1", "s2", 5]}))
    await hub.drain()
    assert client.spaces == {"s1"}


async def test_broadcast_sends_to_subscribers_with_role():
    access = FakeAccess(members={"s1": {"u1", "u2"}}, roles={("u2", "b1"): "none", ("u1", "b1"): "editor"})
    hub = Hub(access)
    c1, cl1 = await join(hub, "u1", "client-1")
    c2, cl2 = await join(hub, "u2", "client-2")
    for cl in (cl1, cl2):
        await hub.handle(cl, json.dumps({"type": "subscribe", "spaceIds": ["s1"]}))
    await hub.broadcast([block("b1")], "client-1")
    await hub.drain()
    assert c1.of("records") == [
        {
            "type": "records",
            "origin": "client-1",
            "records": [{"table": "block", "id": "b1", "version": 3, "value": {"id": "b1", "version": 3, "space_id": "s1"}, "role": "editor"}],
        }
    ]
    assert c2.of("records") == []


async def test_broadcast_skips_other_workspaces():
    hub = Hub(FakeAccess(members={"s1": {"u1"}, "s2": {"u2"}}))
    c1, cl1 = await join(hub, "u1")
    c2, cl2 = await join(hub, "u2")
    await hub.handle(cl1, json.dumps({"type": "subscribe", "spaceIds": ["s1"]}))
    await hub.handle(cl2, json.dumps({"type": "subscribe", "spaceIds": ["s2"]}))
    await hub.broadcast([block("b1", space="s1")], None)
    await hub.drain()
    assert len(c1.of("records")) == 1
    assert c1.of("records")[0]["origin"] is None
    assert c2.of("records") == []


async def test_owner_records_delivered_without_subscription():
    hub = Hub(FakeAccess())
    c1, _ = await join(hub, "u1")
    c2, _ = await join(hub, "u2")
    sv = Change("space_view", {"id": "sv1", "version": 1, "parent_id": "u1"}, "s1")
    await hub.broadcast([sv], None)
    await hub.drain()
    assert [r["id"] for r in c1.of("records")[0]["records"]] == ["sv1"]
    assert c2.of("records") == []


async def test_open_page_receives_changes_without_subscription():
    # 게스트: 공간을 구독하지 않아도 페이지를 열고 있으면 읽을 수 있는 변경을 받는다
    hub = Hub(FakeAccess(pages={"u1": {"p1"}}))
    c1, cl1 = await join(hub, "u1")
    await hub.handle(cl1, json.dumps({"type": "presence", "pageId": "p1", "data": {}}))
    await hub.broadcast([block("b1")], None)
    await hub.drain()
    assert len(c1.of("records")) == 1


async def test_presence_join_move_leave():
    hub = Hub(FakeAccess(pages={"u1": {"p1", "p2"}, "u2": {"p1", "p2"}}))
    c1, cl1 = await join(hub, "u1", "a")
    c2, cl2 = await join(hub, "u2", "b")
    await hub.handle(cl1, json.dumps({"type": "presence", "pageId": "p1", "data": {"x": 1}}))
    await hub.handle(cl2, json.dumps({"type": "presence", "pageId": "p1", "data": None}))
    await hub.drain()
    last = c1.of("presence")[-1]
    await hub.drain()
    assert last["pageId"] == "p1"
    assert last["viewers"] == [
        {"userId": "u1", "clientId": "a", "data": {"x": 1}},
        {"userId": "u2", "clientId": "b", "data": None},
    ] or last["viewers"] == [
        {"userId": "u2", "clientId": "b", "data": None},
        {"userId": "u1", "clientId": "a", "data": {"x": 1}},
    ]
    assert len(last["viewers"]) == 2
    assert len(c2.of("presence")[-1]["viewers"]) == 2

    # u2가 다른 페이지로 이동 → 남은 u1은 viewers 1명
    await hub.handle(cl2, json.dumps({"type": "presence", "pageId": "p2", "data": None}))
    await hub.drain()
    last = c1.of("presence")[-1]
    await hub.drain()
    assert last["pageId"] == "p1" and [v["userId"] for v in last["viewers"]] == ["u1"]

    # 다시 합류한 뒤 연결이 끊기면 남은 사람이 viewers 1명을 받는다
    await hub.handle(cl2, json.dumps({"type": "presence", "pageId": "p1", "data": None}))
    await hub.drain()
    assert len(c1.of("presence")[-1]["viewers"]) == 2
    await hub.disconnect(cl2)
    await hub.drain()
    last = c1.of("presence")[-1]
    await hub.drain()
    assert [v["userId"] for v in last["viewers"]] == ["u1"]


async def test_presence_on_unopenable_page_is_ignored():
    hub = Hub(FakeAccess())
    c1, cl1 = await join(hub, "u1")
    await hub.handle(cl1, json.dumps({"type": "presence", "pageId": "secret", "data": {}}))
    await hub.drain()
    assert cl1.page is None
    assert c1.of("presence") == []


async def test_presence_too_large_is_dropped():
    hub = Hub(FakeAccess(pages={"u1": {"p1"}}))
    c1, cl1 = await join(hub, "u1")
    await hub.handle(cl1, json.dumps({"type": "presence", "pageId": "p1", "data": {"s": "x" * 4097}}))
    await hub.drain()
    assert c1.of("presence")[-1]["viewers"][0]["data"] is None


async def test_failed_send_drops_client_from_broadcast():
    class Broken(FakeConn):
        async def send_text(self, data):
            raise RuntimeError("closed")

    hub = Hub(FakeAccess())
    client = await hub.connect(Broken(), "u1", "c")
    await hub.drain()
    assert client.open is False
    await hub.broadcast([block("b1")], None)  # 예외 없이 지나가야 한다


async def test_end_sessions():
    hub = Hub(FakeAccess())
    a = await hub.connect(FakeConn(), "u1", "a", session="s1")
    b = await hub.connect(FakeConn(), "u1", "b", session="s2")
    c = await hub.connect(FakeConn(), "u2", "c", session="s3")
    assert hub.end_sessions("u1", only="s1") == 1
    assert (a.open, b.open, c.open) == (False, True, True)
    assert hub.end_sessions("u1", keep="s2") == 0
    assert hub.end_sessions("u1") == 1
    assert (b.open, c.open) == (False, True)
    for cl in (a, b, c):
        await hub.disconnect(cl)


async def test_notify_user():
    hub = Hub(FakeAccess())
    c1, _ = await join(hub, "u1")
    c2, _ = await join(hub, "u2")
    await hub.notify_user("u1", {"type": "x"})
    await hub.drain()
    assert c1.of("x") == [{"type": "x"}] and c2.of("x") == []


async def test_stuck_client_does_not_block_broadcast():
    # 읽지 않는 탭: send_text가 영원히 끝나지 않아도 broadcast(요청 경로)는 바로 끝나고, 다른 사람은 받는다
    class Stuck(FakeConn):
        async def send_text(self, data):
            await asyncio.Event().wait()

    hub = Hub(FakeAccess(members={"s1": {"u1", "u2"}}))
    stuck = await hub.connect(Stuck(), "u1", "a")
    c2, cl2 = await join(hub, "u2", "b")
    for cl in (stuck, cl2):
        await hub.handle(cl, json.dumps({"type": "subscribe", "spaceIds": ["s1"]}))
    await asyncio.wait_for(hub.broadcast([block("b1")], None), timeout=1)
    await asyncio.wait_for(hub.broadcast([block("b2")], None), timeout=1)
    await until(lambda: len(c2.of("records")) == 2)
    assert [r["id"] for m in c2.of("records") for r in m["records"]] == ["b1", "b2"]
    await hub.disconnect(stuck)
    await hub.disconnect(cl2)


class SlowAccess(FakeAccess):
    """records가 오래 걸린다(id → 걸리는 초). 방송 순서·요청 경로 분리를 본다."""

    def __init__(self, delays, **kw):
        super().__init__(**kw)
        self.delays = delays

    async def records(self, changes, user_id):
        await asyncio.sleep(max(self.delays.get(ch.record["id"], 0) for ch in changes))
        return await super().records(changes, user_id)


async def test_broadcast_returns_before_delivery():
    hub = Hub(SlowAccess({"b1": 0.2}, members={"s1": {"u1"}}))
    c1, cl1 = await join(hub, "u1")
    await hub.handle(cl1, json.dumps({"type": "subscribe", "spaceIds": ["s1"]}))
    await hub.drain()
    # 방송은 대기열에 넣고 바로 돌아온다(느린 접근 확인을 기다리지 않는다)
    await asyncio.wait_for(hub.broadcast([block("b1")], "x"), timeout=0.05)
    assert c1.of("records") == []
    await hub.drain()
    assert [r["id"] for m in c1.of("records") for r in m["records"]] == ["b1"]
    await hub.disconnect(cl1)


async def test_broadcast_order_kept():
    # 앞 방송이 더 느려도 뒤 방송이 앞지르지 않는다(커밋 순서 유지)
    hub = Hub(SlowAccess({"b1": 0.05, "b2": 0}, members={"s1": {"u1", "u2"}}))
    conns = []
    for uid in ("u1", "u2"):
        conn, cl = await join(hub, uid, uid)
        await hub.handle(cl, json.dumps({"type": "subscribe", "spaceIds": ["s1"]}))
        conns.append(conn)
    await hub.broadcast([block("b1")], None)
    await hub.broadcast([block("b2")], None)
    await hub.drain()
    for conn in conns:
        assert [r["id"] for m in conn.of("records") for r in m["records"]] == ["b1", "b2"]


async def test_broadcast_failure_does_not_stop_worker(caplog):
    class Flaky(FakeAccess):
        async def records(self, changes, user_id):
            if changes[0].record["id"] == "bad":
                raise RuntimeError("접근 확인 실패")
            return await super().records(changes, user_id)

    hub = Hub(Flaky(members={"s1": {"u1"}}))
    c1, cl1 = await join(hub, "u1")
    await hub.handle(cl1, json.dumps({"type": "subscribe", "spaceIds": ["s1"]}))
    await hub.broadcast([block("bad")], None)
    await hub.broadcast([block("b2")], None)
    await hub.drain()
    assert [r["id"] for m in c1.of("records") for r in m["records"]] == ["b2"]
    assert any("방송" in r.getMessage() for r in caplog.records)


async def test_broadcast_passes_only_subscribed_changes_in_one_call():
    # 구독·소유자 판단은 허브가 하고, 통과한 변경만 클라이언트마다 records 한 번으로 넘긴다
    calls = []

    class Counting(FakeAccess):
        async def records(self, changes, user_id):
            calls.append((user_id, [ch.record["id"] for ch in changes]))
            return await super().records(changes, user_id)

    hub = Hub(Counting(members={"s1": {"u1"}}))
    _, cl1 = await join(hub, "u1")
    await join(hub, "u2")
    await hub.handle(cl1, json.dumps({"type": "subscribe", "spaceIds": ["s1"]}))
    await hub.broadcast([block("b1"), block("b2"), block("x", space="s2")], None)
    await hub.drain()
    assert calls == [("u1", ["b1", "b2"])]


async def test_queue_overflow_closes_connection(monkeypatch):
    import app.realtime.hub as hub_module

    monkeypatch.setattr(hub_module, "MAX_QUEUED", 3)
    closed = []

    class Stuck(FakeConn):
        async def send_text(self, data):
            await asyncio.Event().wait()

        async def close(self):
            closed.append(True)

    hub = Hub(FakeAccess())
    client = await hub.connect(Stuck(), "u1", "a")
    for i in range(6):
        await hub.notify_user("u1", {"type": "x", "i": i})
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert client.open is False
    assert closed == [True]
    await hub.disconnect(client)


async def test_disconnect_cancels_writer():
    hub = Hub(FakeAccess())
    _, client = await join(hub, "u1")
    task = client.writer
    await hub.disconnect(client)
    await asyncio.sleep(0)
    assert task.done()


async def test_viewer_removed_after_losing_access():
    access = FakeAccess(pages={"u1": {"p1"}, "u2": {"p1"}})
    hub = Hub(access)
    c1, cl1 = await join(hub, "u1", "a")
    c2, cl2 = await join(hub, "u2", "b")
    for cl in (cl1, cl2):
        await hub.handle(cl, json.dumps({"type": "presence", "pageId": "p1", "data": {}}))
    await hub.drain()
    access.pages["u2"] = set()
    before1, before2 = len(c1.of("presence")), len(c2.of("presence"))
    await hub.broadcast([block("p1")], None)
    await hub.drain()
    assert cl2.page is None and cl2.presence is None
    assert len(c1.of("presence")) == before1 + 1
    assert [v["userId"] for v in c1.of("presence")[-1]["viewers"]] == ["u1"]
    assert len(c2.of("presence")) == before2  # 빠진 사람은 더 받지 않는다
    await hub.handle(cl1, json.dumps({"type": "presence", "pageId": "p1", "data": {"x": 1}}))
    await hub.drain()
    assert len(c2.of("presence")) == before2


async def test_presence_not_rechecked_for_unrelated_tables():
    access = FakeAccess(pages={"u1": {"p1"}})
    hub = Hub(access)
    _, cl1 = await join(hub, "u1")
    await hub.handle(cl1, json.dumps({"type": "presence", "pageId": "p1", "data": {}}))
    await hub.drain()
    access.page_calls.clear()
    await hub.broadcast([Change("space_view", {"id": "sv1", "version": 1, "parent_id": "u1"}, "s1")], None)
    await hub.drain()
    assert access.page_calls == []
    # 관련 있는 변경이면 같은 (사용자, 페이지)는 한 번만 확인한다
    _, cl1b = await join(hub, "u1", "c2")
    await hub.handle(cl1b, json.dumps({"type": "presence", "pageId": "p1", "data": {}}))
    access.page_calls.clear()
    await hub.broadcast([block("b1"), block("b2")], None)
    await hub.drain()
    assert access.page_calls == [("p1", "u1")]


async def test_recheck_does_not_evict_from_new_page_after_move():
    gate = asyncio.Event()

    class SlowAccess(FakeAccess):
        async def page(self, page_id, user_id):
            self.page_calls.append((page_id, user_id))
            if page_id == "p1":
                await gate.wait()  # 확인하는 동안 클라이언트가 p2로 옮긴다
                return False
            return True

    hub = Hub(SlowAccess())
    _, cl = await join(hub, "u1")
    cl.page = "p1"
    await hub.broadcast([block("p1")], None)
    await until(lambda: ("p1", "u1") in hub.access.page_calls)
    cl.page = "p2"
    gate.set()
    await hub.drain()
    assert cl.page == "p2"


async def test_consecutive_broadcasts_coalesce_recheck_but_still_evict():
    access = FakeAccess(pages={"u1": {"p1"}})
    hub = Hub(access)
    _, cl = await join(hub, "u1")
    await hub.handle(cl, json.dumps({"type": "presence", "pageId": "p1", "data": {}}))
    await hub.drain()
    access.page_calls.clear()
    n = 10
    access.pages["u1"] = set()
    for i in range(n):
        await hub.broadcast([block(f"b{i}")], None)
    await hub.drain()
    assert 1 <= len(access.page_calls) < n
    assert cl.page is None


async def test_access_lost_message():
    access = FakeAccess(pages={"u1": {"p1"}, "u2": {"p1"}})
    hub = Hub(access)
    c1, cl1 = await join(hub, "u1", "a")
    c2, cl2 = await join(hub, "u2", "b")
    for cl in (cl1, cl2):
        await hub.handle(cl, json.dumps({"type": "presence", "pageId": "p1", "data": {}}))
    await hub.drain()
    access.pages["u2"] = set()
    await hub.broadcast([block("p1")], None)
    await hub.drain()
    assert c2.of("page_access_lost") == [{"type": "page_access_lost", "pageId": "p1"}]
    assert c1.of("page_access_lost") == []
    assert [v["userId"] for v in c1.of("presence")[-1]["viewers"]] == ["u1"]
    # 이미 page가 비었으니 같은 변경을 다시 방송해도 또 보내지 않는다
    await hub.broadcast([block("p1")], None)
    await hub.drain()
    assert len(c2.of("page_access_lost")) == 1


async def test_no_lost_message_when_allowed():
    hub = Hub(FakeAccess(pages={"u1": {"p1"}}))
    c1, cl1 = await join(hub, "u1")
    await hub.handle(cl1, json.dumps({"type": "presence", "pageId": "p1", "data": {}}))
    await hub.broadcast([block("p1")], None)
    await hub.drain()
    assert c1.of("page_access_lost") == []
    assert cl1.page == "p1"


class NotificationAccess(FakeAccess):
    """notification은 user_id가 같을 때만 editor, 아니면 none(record_role 규칙과 같다)."""

    async def records(self, changes, user_id):
        out = []
        for ch in changes:
            rec = ch.record
            role = ("editor" if rec.get("user_id") == user_id else "none") if ch.table == "notification" else "reader"
            if role != "none":
                out.append({"table": ch.table, "id": rec.get("id"), "version": rec.get("version"), "value": rec, "role": role})
        return out


async def test_notification_goes_to_owner_only():
    hub = Hub(NotificationAccess())
    c1, _ = await join(hub, "u1", "c1")
    c2, _ = await join(hub, "u2", "c2")
    n = Change("notification", {"id": "n1", "version": 1, "space_id": "S", "user_id": "u2"}, "S")
    await hub.broadcast([n], None)
    await hub.drain()
    assert c1.of("records") == []
    [msg] = c2.of("records")
    assert msg["records"][0]["role"] == "editor" and msg["records"][0]["id"] == "n1"
