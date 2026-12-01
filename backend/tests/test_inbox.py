from app.notifications.inbox import inbox_type_of
from app.notifications.notify import push_notification
from app.records.serverwrite import ServerWrite
from app.records.store import get_record, new_id
from tests.db_fixtures import add_permissions, create_database, dbws, set_fields, text  # noqa: F401
from tests.members_fixtures import add_now, as_user, call, hooks, mws  # noqa: F401

NAMES = ("getInbox", "countUnreadInbox", "markAllNotificationsReadInSpace", "archiveReadNotifications",
         "archiveAllNotifications")


async def push(db, **fields) -> dict:
    async with ServerWrite(db) as w:
        return await push_notification(w, **fields)


async def save_block(db, id, parent, space, typ="text", ptable="block", **extra) -> None:
    async with ServerWrite(db) as w:
        await w.save("block", {"id": id, "type": typ, "space_id": space, "alive": True, "parent_id": parent,
                               "parent_table": ptable, **extra})


async def thread(db, block_id, space, author, n=2, **extra) -> tuple[str, list[str]]:
    did, cids = new_id(), [new_id() for _ in range(n)]
    async with ServerWrite(db) as w:
        await w.save("discussion", {"id": did, "parent_id": block_id, "parent_table": "block", "space_id": space,
                                    "comments": cids, "resolved": False, "alive": True, **extra})
        for cid in cids:
            await w.save("comment", {"id": cid, "parent_id": did, "parent_table": "discussion", "space_id": space,
                                     "text": text("댓글"), "created_by_id": author, "alive": True})
    return did, cids


def test_inbox_type_of():
    assert inbox_type_of("mention") == "mentions"
    assert inbox_type_of("comment") == "discussions"
    assert inbox_type_of("page_edit") == "updates"
    assert inbox_type_of("team_join_requested") == "access"
    assert inbox_type_of("space_member_requested") == "workspace"
    assert inbox_type_of("알수없음") == "updates"


async def test_get_inbox_lists_own(client, db, dbws):
    s, home, u1, u2 = dbws["space"], dbws["team_home"], dbws["u1"], dbws["u2"]
    b = new_id()
    await save_block(db, b, home, s)
    did, cids = await thread(db, b, s, u1)
    m = await push(db, user_id=u2, space_id=s, type="mention", navigable_block_id=b, actor_id=u1, now=1)
    c = await push(db, user_id=u2, space_id=s, type="comment", navigable_block_id=b, actor_id=u1,
                   discussion_id=did, comment_id=cids[1], now=2)
    await as_user(client, "kim@example.com")
    out = (await call(client, "getInbox", {"spaceId": s})).json()
    assert out["notificationIds"] == [c["id"], m["id"]]
    assert out["items"][0] == {"id": c["id"], "pageId": home, "group": "discussions"}
    rm = out["recordMap"]
    assert {c["id"], m["id"]} <= set(rm["notification"])
    assert rm["notification"][c["id"]]["value"]["role"] == "editor"
    assert {home, b} <= set(rm["block"])
    assert did in rm["discussion"] and set(cids) <= set(rm["comment"])
    assert u1 in rm["lit_user"]
    assert out["unreadCount"] == 2
    await as_user(client, "hong@example.com")
    assert (await call(client, "getInbox", {"spaceId": s})).json()["notificationIds"] == []


async def test_inbox_status_and_types(client, db, dbws):
    s, u2 = dbws["space"], dbws["u2"]
    a = await push(db, user_id=u2, space_id=s, type="mention", now=1)
    r = await push(db, user_id=u2, space_id=s, type="comment", now=2)
    await set_fields(db, "notification", r["id"], read=True)
    x = await push(db, user_id=u2, space_id=s, type="comment", now=3)
    await set_fields(db, "notification", x["id"], archived=True)
    await as_user(client, "kim@example.com")

    async def ids(**body):
        return (await call(client, "getInbox", {"spaceId": s, **body})).json()["notificationIds"]

    assert await ids(status="unread") == [a["id"]]
    assert await ids(status="archived") == [x["id"]]
    assert await ids(status="엉뚱함") == [r["id"], a["id"]]
    assert await ids(types=["mentions"]) == [a["id"]]


async def test_inbox_hides_unreadable(client, db, dbws):
    s, u2 = dbws["space"], dbws["u2"]
    hidden = new_id()
    await save_block(db, hidden, dbws["private"], s)
    await push(db, user_id=u2, space_id=s, type="mention", navigable_block_id=hidden)
    # 데이터베이스 편집자는 모든 값을 보므로 u2에게는 읽기만 준다
    d = await create_database(client, s, dbws["private"], schema={
        "title": {"name": "이름", "type": "title"},
        "pay": {"name": "급여", "type": "number", "property_permissions": {"default_access": "none"}},
    }, rows=[{"title": "행"}])
    await add_permissions(db, d["block"], {"type": "user_permission", "user_id": u2, "role": "reader"})
    row = d["rows"][0]
    did, _ = await thread(db, row, s, dbws["u1"], property_id="pay")
    await push(db, user_id=u2, space_id=s, type="comment", navigable_block_id=row, discussion_id=did)
    g = await push(db, user_id=u2, space_id=s, type="access_requested", navigable_block_id=hidden,
                   activity={"kind": "guest_invite"})
    await as_user(client, "kim@example.com")
    out = (await call(client, "getInbox", {"spaceId": s})).json()
    assert out["notificationIds"] == [g["id"]]
    assert out["items"] == [{"id": g["id"], "pageId": None, "group": "access"}]


async def test_inbox_guest_items(client, db, dbws):
    await as_user(client, "park@example.com")
    s4 = (await call(client, "createWorkspace", {"name": "박의 공간"})).json()["spaceId"]
    n = await push(db, user_id=dbws["u4"], space_id=dbws["space"], type="team_invite")
    assert (await call(client, "getInbox", {"spaceId": s4})).json()["notificationIds"] == [n["id"]]
    assert (await call(client, "countUnreadInbox", {"spaceId": s4})).json() == {"count": 1}


async def test_inbox_workspace_updates(client, db, dbws):
    await as_user(client, "kim@example.com")
    out = (await call(client, "getInbox", {"spaceId": dbws["space"], "status": "workspace"})).json()
    assert out["notificationIds"] == []
    home = next(u for u in out["updates"] if u["pageId"] == dbws["team_home"])
    assert home["editorId"] == dbws["u1"] and home["created"] is True
    assert dbws["private"] not in {u["pageId"] for u in out["updates"]}


async def test_bulk_actions(client, db, dbws, hooks):
    s, u2 = dbws["space"], dbws["u2"]
    ns = [await push(db, user_id=u2, space_id=s, type="mention", now=i + 1) for i in range(3)]
    await set_fields(db, "notification", ns[0]["id"], read=True)
    await as_user(client, "kim@example.com")
    hooks.clear()
    assert (await call(client, "markAllNotificationsReadInSpace", {"spaceId": s})).json() == {"count": 2}
    for n in ns:
        assert (await get_record(db, "notification", n["id"]))["read"] is True
    assert hooks and all(origin is None for _, origin in hooks)
    assert (await call(client, "archiveReadNotifications", {"spaceId": s})).json() == {"count": 3}
    assert (await call(client, "archiveAllNotifications", {"spaceId": s})).json() == {"count": 0}


async def test_bulk_actions_own_only(client, db, dbws):
    s = dbws["space"]
    mine = await push(db, user_id=dbws["u2"], space_id=s, type="mention")
    other = await push(db, user_id=dbws["u1"], space_id=s, type="mention")
    await as_user(client, "kim@example.com")
    assert (await call(client, "archiveAllNotifications", {"spaceId": s})).json() == {"count": 1}
    assert (await get_record(db, "notification", mine["id"]))["archived"] is True
    assert (await get_record(db, "notification", other["id"]))["archived"] is False


async def test_inbox_requires_login(client):
    for name in NAMES:
        assert (await call(client, name, {"spaceId": "s"})).status_code == 401
