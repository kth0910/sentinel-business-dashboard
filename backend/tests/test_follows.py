from app.notifications.follows import followers_of
from app.records.serverwrite import ServerWrite
from app.records.store import get_record, new_id
from tests.db_fixtures import add_permissions, create_database, dbws, set_fields  # noqa: F401
from tests.members_fixtures import as_user, call, hooks, mws  # noqa: F401


async def test_default_levels(client, dbws):
    home = dbws["team_home"]
    out = (await call(client, "getPageNotifySettings", {"pageId": home})).json()
    assert {k: out[k] for k in ("level", "followId")} == {"level": "all_comments", "followId": None}
    await as_user(client, "kim@example.com")
    assert (await call(client, "getPageNotifySettings", {"pageId": home})).json()["level"] == "replies_and_mentions"
    assert (await call(client, "getPageNotifySettings", {"pageId": dbws["private"]})).status_code == 404
    await call(client, "signOut")
    client.cookies.clear()
    assert (await call(client, "getPageNotifySettings", {"pageId": home})).status_code == 401


async def test_set_level(client, db, dbws):
    home = dbws["team_home"]
    await as_user(client, "kim@example.com")
    out = (await call(client, "setPageNotifySettings", {"pageId": home, "level": "replies_and_mentions"})).json()
    fid = out["followId"]
    assert isinstance(fid, str) and fid in out["recordMap"]["follow"]
    saved = await get_record(db, "follow", fid)
    assert saved["follow_settings"] == {"level": "replies_and_mentions"}
    out = (await call(client, "setPageNotifySettings", {"pageId": home, "level": "all_comments"})).json()
    assert out["followId"] == fid
    assert (await get_record(db, "follow", fid))["created_time"] == saved["created_time"]
    got = (await call(client, "getPageNotifySettings", {"pageId": home})).json()
    assert got["level"] == "all_comments" and got["followId"] == fid


async def test_set_level_rules(client, db, dbws):
    home = dbws["team_home"]
    d = await create_database(client, dbws["space"], dbws["private"], rows=[{"title": "행"}])
    await add_permissions(db, d["block"], {"type": "user_permission", "user_id": dbws["u2"], "role": "reader"})
    await as_user(client, "kim@example.com")

    async def level(page, lv):
        return (await call(client, "setPageNotifySettings", {"pageId": page, "level": lv})).json()["level"]

    assert await level(home, "엉뚱함") == "all_comments"
    assert await level(home, "all_updates") == "all_comments"
    assert await level(d["rows"][0], "important_updates") == "important_updates"


async def test_followers_of(db, dbws):
    page = dbws["team_home"]
    ids = [new_id() for _ in range(3)]
    async with ServerWrite(db) as w:
        for fid, uid in zip(ids, (dbws["u1"], dbws["u2"], dbws["u3"])):
            await w.save("follow", {"id": fid, "user_id": uid, "navigable_block_id": page, "following": True,
                                    "space_id": dbws["space"]})
    await set_fields(db, "follow", ids[2], following=False)
    assert sorted(f["id"] for f in await followers_of(db, page)) == sorted(ids[:2])
