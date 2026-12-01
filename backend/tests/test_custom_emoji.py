# 사용자 정의 이모지 RPC(addCustomEmoji·editCustomEmoji·removeCustomEmoji): 서버만 space.settings.custom_emojis를 바꾸고,
# 주소는 부르는 사람이 읽을 수 있는 `/files/` 파일이나 http(s)만 받는다.
from app.records.store import get_record
from tests.db_fixtures import as_user, call, dbws  # noqa: F401  (dbws는 픽스처)
from tests.file_fixtures import upload_dir  # noqa: F401  (upload_dir는 픽스처)
from tests.members_fixtures import add_now, mws  # noqa: F401
from tests.test_apply_changes import apply, op, tx
from tests.test_file_refs import add_image, own_private_page, uploaded

U1, U2, U3, U4 = "hong@example.com", "kim@example.com", "lee@example.com", "park@example.com"
NEED_IMAGE = "이미지를 먼저 올려 주세요."


async def emojis(db, space_id: str) -> list[dict]:
    space = await get_record(db, "space", space_id)
    return (space.get("settings") or {}).get("custom_emojis") or []


async def add(client, space_id, name, url):
    return await call(client, "addCustomEmoji", {"spaceId": space_id, "name": name, "url": url})


async def test_add_edit_remove_emoji(client, db, dbws, upload_dir):
    s = dbws["space"]
    fid, url = await uploaded(client)  # u1(소유자)이 올림
    res = await add(client, s, "Party Time", url)
    assert res.status_code == 200, res.text
    body = res.json()
    emoji = body["emoji"]
    assert emoji["name"] == "party-time" and emoji["url"] == url
    assert emoji["created_by_id"] == dbws["u1"] and emoji["created_time"] > 0 and emoji["id"]
    assert body["recordMap"]["space"][s]["value"]["value"]["id"] == s
    saved = await emojis(db, s)
    assert saved[0] == emoji

    # 멤버 u2는 공간 참조로 그 파일을 받는다
    await as_user(client, U2)
    got = await client.get(url)
    assert got.status_code == 200
    # u2는 u1의 이모지를 바꿀 수 없다
    res = await call(client, "editCustomEmoji", {"spaceId": s, "emojiId": emoji["id"], "name": "mine", "url": url})
    assert res.status_code == 403 and res.json()["message"] == "이 이모지를 바꿀 수 없습니다."
    # u2가 자기 이모지를 추가하고 지운다(새 것이 맨 앞)
    res = await add(client, s, "kim_1", "https://example.com/k.png")
    assert res.status_code == 200, res.text
    kim = res.json()["emoji"]
    assert [e["name"] for e in await emojis(db, s)] == ["kim_1", "party-time"]
    res = await call(client, "removeCustomEmoji", {"spaceId": s, "emojiId": kim["id"]})
    assert res.status_code == 200, res.text
    assert "recordMap" in res.json()
    assert [e["name"] for e in await emojis(db, s)] == ["party-time"]
    # u2가 다시 추가하고, u2는 u1의 것을 지울 수 없다
    res = await add(client, s, "kim-2", "https://example.com/k.png")
    assert res.status_code == 200, res.text
    kim2 = res.json()["emoji"]
    res = await call(client, "removeCustomEmoji", {"spaceId": s, "emojiId": emoji["id"]})
    assert res.status_code == 403
    assert res.json()["message"] == "이모지를 추가한 사람이나 워크스페이스 소유자만 지울 수 있습니다."

    # u1이 이름을 바꾼다
    await as_user(client, U1)
    res = await call(client, "editCustomEmoji", {"spaceId": s, "emojiId": emoji["id"], "name": "party", "url": url})
    assert res.status_code == 200, res.text
    assert res.json()["recordMap"]["space"][s]["value"]["value"]["id"] == s
    saved = await emojis(db, s)
    edited = next(e for e in saved if e["id"] == emoji["id"])
    assert edited["name"] == "party" and edited["url"] == url and edited["created_by_id"] == dbws["u1"]
    # 다른 이모지와 같은 이름으로는 못 바꾼다(자기 이름 그대로는 됨)
    res = await call(client, "editCustomEmoji", {"spaceId": s, "emojiId": emoji["id"], "name": "kim-2", "url": url})
    assert res.status_code == 400 and res.json()["message"] == "이미 쓰는 이름입니다."
    res = await call(client, "editCustomEmoji", {"spaceId": s, "emojiId": emoji["id"], "name": "party", "url": url})
    assert res.status_code == 200, res.text
    # 없는 이모지
    res = await call(client, "editCustomEmoji", {"spaceId": s, "emojiId": "nope", "name": "x", "url": url})
    assert res.status_code == 404 and res.json()["message"] == "이모지를 찾을 수 없습니다."
    res = await call(client, "removeCustomEmoji", {"spaceId": s, "emojiId": "nope"})
    assert res.status_code == 404 and res.json()["message"] == "이모지를 찾을 수 없습니다."
    # 소유자는 u2의 이모지를 지울 수 있다
    res = await call(client, "removeCustomEmoji", {"spaceId": s, "emojiId": kim2["id"]})
    assert res.status_code == 200, res.text
    assert [e["name"] for e in await emojis(db, s)] == ["party"]


async def test_emoji_rules(client, db, dbws, upload_dir):
    s = dbws["space"]
    link = "https://example.com/a.png"
    res = await add(client, s, "한글", link)
    assert res.status_code == 400
    assert res.json()["message"] == "이모지 이름에는 영문 소문자, 숫자, -, _만 쓸 수 있습니다."
    for bad in ("", "   ", "a" * 50, "a.b", None, 3):
        res = await add(client, s, bad, link)
        assert res.status_code == 400, bad
    # 화면과 같이 49자까지
    res = await add(client, s, "a" * 49, link)
    assert res.status_code == 200, res.text
    assert (await add(client, s, "  Hello  World ", link)).json()["emoji"]["name"] == "hello-world"
    res = await add(client, s, "Hello World", link)
    assert res.status_code == 400 and res.json()["message"] == "“hello-world” 이모지가 이미 있습니다."
    # 멤버가 아님
    await as_user(client, U4)
    res = await add(client, s, "park", link)
    assert res.status_code == 403 and res.json()["message"] == "워크스페이스 멤버가 아닙니다."
    # 없는 공간
    res = await add(client, "no-such-space", "x", link)
    assert res.status_code == 404 and res.json()["message"] == "워크스페이스를 찾을 수 없습니다."
    # 소유자가 "이모지 추가 제한"을 켜면 일반 멤버는 못 더한다
    await as_user(client, U1)
    res = await apply(client, tx(op("space", s, ["settings", "emoji_admin_only"], "set", True, space_id=s)))
    assert res.status_code == 200, res.text
    await as_user(client, U2)
    res = await add(client, s, "kim", link)
    assert res.status_code == 403
    assert res.json()["message"] == "워크스페이스 소유자만 이모지를 추가할 수 있습니다."
    await as_user(client, U1)
    assert (await add(client, s, "owner-ok", link)).status_code == 200
    # 로그인하지 않음
    await call(client, "signOut")
    client.cookies.clear()
    for name, body in (
        ("addCustomEmoji", {"spaceId": s, "name": "x", "url": link}),
        ("editCustomEmoji", {"spaceId": s, "emojiId": "e", "name": "x", "url": link}),
        ("removeCustomEmoji", {"spaceId": s, "emojiId": "e"}),
    ):
        res = await call(client, name, body)
        assert res.status_code == 401, name


async def test_emoji_limit(client, db, dbws, upload_dir):
    from tests.db_fixtures import set_fields

    s = dbws["space"]
    many = [{"id": f"e{i}", "name": f"e{i}", "url": "https://example.com/a.png", "created_by_id": dbws["u1"],
             "created_time": 1} for i in range(1000)]
    space = await get_record(db, "space", s)
    await set_fields(db, "space", s, settings={**(space.get("settings") or {}), "custom_emojis": many})
    res = await add(client, s, "one-more", "https://example.com/a.png")
    assert res.status_code == 400 and res.json()["message"] == "이모지는 1,000개까지 추가할 수 있습니다."


async def test_emoji_url_rules(client, db, dbws, upload_dir):
    s = dbws["space"]
    for bad in (
        "data:image/png;base64,iVBORw0KGgo=", "javascript:alert(1)", "//evil.example.com/a.png", "ftp://x/a.png",
        "https://example.com/" + "a" * 2048, "", None, 5, "/files/not-a-file/a.png",
    ):
        res = await add(client, s, "bad", bad)
        assert res.status_code == 400, bad
        assert res.json()["message"] == NEED_IMAGE
    res = await add(client, s, "web", "https://example.com/a.png")
    assert res.status_code == 200, res.text
    res = await add(client, s, "web2", "HTTP://example.com/a.png")
    assert res.status_code == 200, res.text

    # u1이 올려 자기 개인 페이지에만 넣은 파일: u3(멤버)은 읽을 수 없으므로 그 주소로 이모지를 만들 수 없다
    fid, url = await uploaded(client)
    pid = await own_private_page(client, db, s, dbws["u1"])
    _, res = await add_image(client, s, pid, url)
    assert res.status_code == 200, res.text
    await as_user(client, U3)
    assert (await client.get(url)).status_code == 404
    for sneaky in (url, f"https://example.com{url}", url.upper().replace("/FILES/", "/files/")):
        res = await add(client, s, "stolen", sneaky)
        assert res.status_code == 400, sneaky
        assert res.json()["message"] == NEED_IMAGE
    # 수정으로 넣는 것도 같다
    res = await add(client, s, "lee", "https://example.com/l.png")
    assert res.status_code == 200, res.text
    lee = res.json()["emoji"]
    res = await call(client, "editCustomEmoji", {"spaceId": s, "emojiId": lee["id"], "name": "lee", "url": url})
    assert res.status_code == 400 and res.json()["message"] == NEED_IMAGE
    assert (await client.get(url)).status_code == 404
    # 올린 사람(u1)은 넣을 수 있고, 그 뒤 멤버 u3도 공간 참조로 받는다
    await as_user(client, U1)
    res = await add(client, s, "mine", url)
    assert res.status_code == 200, res.text
    await as_user(client, U3)
    assert (await client.get(url)).status_code == 200


async def test_client_cannot_write_emojis(client, db, dbws, upload_dir):
    s = dbws["space"]
    fake = [{"id": "e1", "name": "fake", "url": "https://example.com/a.png", "created_by_id": dbws["u1"],
             "created_time": 1}]
    res = await apply(client, tx(op("space", s, ["settings", "custom_emojis"], "set", fake, space_id=s)))
    assert res.status_code == 403, res.text
    assert await emojis(db, s) == []


async def test_edit_keeps_stored_url(client, db, dbws, upload_dir):
    # 예전에 저장된 주소(data: 등, 지금 규칙으로는 못 넣는 값)여도 주소를 그대로 두고 이름만 바꾸는 것은 된다
    from tests.db_fixtures import set_fields

    s = dbws["space"]
    old = {"id": "e-old", "name": "old", "url": "data:image/png;base64,iVBORw0KGgo=", "created_by_id": dbws["u1"],
           "created_time": 1}
    space = await get_record(db, "space", s)
    await set_fields(db, "space", s, settings={**(space.get("settings") or {}), "custom_emojis": [old]})
    res = await call(client, "editCustomEmoji", {"spaceId": s, "emojiId": "e-old", "name": "renamed", "url": old["url"]})
    assert res.status_code == 200, res.text
    assert [(e["name"], e["url"]) for e in await emojis(db, s)] == [("renamed", old["url"])]
    # 주소를 바꾸면 규칙을 본다
    res = await call(client, "editCustomEmoji", {"spaceId": s, "emojiId": "e-old", "name": "renamed", "url": "javascript:x"})
    assert res.status_code == 400 and res.json()["message"] == NEED_IMAGE


async def test_former_member_cannot_edit_or_remove(client, db, dbws, upload_dir):
    from tests.db_fixtures import set_fields

    s = dbws["space"]
    await as_user(client, U2)
    res = await add(client, s, "kim", "https://example.com/k.png")
    assert res.status_code == 200, res.text
    kim = res.json()["emoji"]
    # u2가 워크스페이스에서 나감(권한 목록에서 뺌)
    space = await get_record(db, "space", s)
    await set_fields(db, "space", s, permissions=[
        p for p in space.get("permissions") or [] if p.get("user_id") != dbws["u2"]
    ])
    res = await call(client, "editCustomEmoji", {"spaceId": s, "emojiId": kim["id"], "name": "kim2", "url": kim["url"]})
    assert res.status_code == 403 and res.json()["message"] == "워크스페이스 멤버가 아닙니다."
    res = await call(client, "removeCustomEmoji", {"spaceId": s, "emojiId": kim["id"]})
    assert res.status_code == 403 and res.json()["message"] == "워크스페이스 멤버가 아닙니다."
    assert [e["name"] for e in await emojis(db, s)] == ["kim"]


async def test_gc_keeps_emoji_file(client, db, dbws, upload_dir):
    # 서버 쓰기(addCustomEmoji)로 space.settings에 넣은 이모지 파일은 오래돼도 정리 명령이 지우지 않는다
    from sqlalchemy import update

    from app.files.gc import collect_garbage
    from app.files.rules import path_of
    from app.files.store import files, file_row
    from app.records.store import now_ms

    s = dbws["space"]
    fid, url = await uploaded(client)
    orphan, _ = await uploaded(client)  # 어디에도 넣지 않은 파일(지워져야 함)
    assert (await add(client, s, "keep", url)).status_code == 200
    await db.execute(update(files).where(files.c.id.in_([fid, orphan])).values(created_time=1))
    await db.commit()
    report = await collect_garbage(db, upload_dir, dry_run=False, now_ms=now_ms())
    assert report.orphan_files == 1
    assert await file_row(db, orphan) is None and not path_of(upload_dir, orphan).exists()
    assert await file_row(db, fid) is not None and path_of(upload_dir, fid).is_file()
    await as_user(client, U2)
    assert (await client.get(url)).status_code == 200
