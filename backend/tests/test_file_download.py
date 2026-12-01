# 파일 내려받기(GET|HEAD /files/{id}/{name}): 올린 사람이거나 그 파일을 담은 레코드를 지금 읽을 수 있는 사람만 받는다.
# 거절은 모두 404(존재를 알리지 않음). 헤더는 file_headers 그대로(nosniff, 샌드박스, 실행될 수 있는 형식은 내려받기).
from sqlalchemy import update

from app.files.refs import file_refs
from app.files.rules import path_of
from app.files.store import store_bytes, upload_root
from app.records.store import get_record, new_id
from tests.comment_fixtures import add_thread
from tests.db_fixtures import add_permissions, as_user, call, create_database, dbws, person, set_fields, text  # noqa: F401
from tests.file_fixtures import HTML_EVIL, PDF_TINY, PNG_1PX, SVG_EVIL, upload, upload_dir  # noqa: F401
from tests.members_fixtures import mws  # noqa: F401
from tests.test_apply_changes import apply, op, tx
from tests.test_file_refs import add_image, image_ops

NOT_FOUND = "파일을 찾을 수 없습니다."


async def uploaded(client, data=PNG_1PX, **kw) -> tuple[str, str]:
    res = await upload(client, data, **kw)
    assert res.status_code == 200, res.text
    return res.json()["id"], res.json()["url"]


def assert_not_found(res) -> None:
    assert res.status_code == 404, res.text
    assert res.text == NOT_FOUND
    assert res.headers["content-type"].startswith("text/plain")


async def sign_out(client) -> None:
    await call(client, "signOut")
    client.cookies.clear()


def file_value(name: str, url: str) -> list:
    """파일 속성 값(화면 MiscEditors.tsx): [[이름, [["a", 주소]]]]."""
    return [[name, [["a", url]]]]


async def subpage(client, space_id: str, parent_id: str, title: str = "하위 페이지") -> str:
    pid = new_id()
    res = await apply(client, tx(
        op("block", pid, [], "set", {"id": pid, "type": "page", "properties": {"title": text(title)},
                                     "parent_id": parent_id, "parent_table": "block", "alive": True,
                                     "space_id": space_id}, space_id=space_id),
        op("block", parent_id, ["content"], "listAfter", {"id": pid}, space_id=space_id),
    ))
    assert res.status_code == 200, res.text
    return pid


async def test_owner_downloads(client, db, dbws, upload_dir):
    fid, url = await uploaded(client)
    res = await client.get(url)
    assert res.status_code == 200, res.text
    assert res.content == PNG_1PX
    assert res.headers["content-type"] == "image/png"
    assert res.headers["content-disposition"].startswith("inline;")
    assert res.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in res.headers["content-security-policy"]
    assert res.headers["cache-control"] == "private, max-age=3600"
    res = await client.head(url)
    assert res.status_code == 200
    assert res.content == b""
    assert res.headers["content-length"] == str(len(PNG_1PX))
    res = await client.get(url, headers={"Range": "bytes=0-3"})
    assert res.status_code == 206
    assert res.content == PNG_1PX[:4]
    # 이름 없는 주소, 다른 이름(무시하고 저장된 이름으로 보냄)
    res = await client.get(f"/files/{fid}")
    assert res.status_code == 200 and res.content == PNG_1PX
    res = await client.get(f"/files/{fid}/다른이름.exe")
    assert res.status_code == 200
    assert 'filename="a.png"' in res.headers["content-disposition"]


async def test_download_needs_reference_access(client, db, dbws, upload_dir):
    s, page = dbws["space"], dbws["private"]
    fid, url = await uploaded(client)
    await as_user(client, "kim@example.com")
    assert_not_found(await client.get(url))  # 아직 어디에도 넣지 않은 남의 파일
    await as_user(client, "hong@example.com")
    _, res = await add_image(client, s, page, url)
    assert res.status_code == 200, res.text
    before = (await get_record(db, "block", page)).get("permissions")
    await as_user(client, "kim@example.com")
    assert_not_found(await client.get(url))  # 공유받지 않은 개인 페이지의 그림
    await add_permissions(db, page, {"type": "user_permission", "user_id": dbws["u2"], "role": "reader"})
    res = await client.get(url)
    assert res.status_code == 200 and res.content == PNG_1PX
    await set_fields(db, "block", page, permissions=before)
    assert_not_found(await client.get(url))
    await sign_out(client)
    assert_not_found(await client.get(url))
    await as_user(client, "hong@example.com")
    await sign_out(client)
    assert_not_found(await client.get(url))  # 올린 사람의 파일도 로그인하지 않으면 404


async def _database(client, db, w, schema, rows):
    d = await create_database(client, w["space"], w["private"], schema=schema, rows=rows)
    await add_permissions(db, d["block"], {"type": "user_permission", "user_id": w["u2"], "role": "reader"})
    return d


FILE_SCHEMA = {
    "title": {"name": "이름", "type": "title"},
    "doc": {"name": "문서", "type": "file", "property_permissions": {"default_access": "none"}},
    "open": {"name": "공개", "type": "file"},
}


async def test_hidden_property_file(client, db, dbws, upload_dir):
    _, url_a = await uploaded(client, name="a.png")
    _, url_b = await uploaded(client, name="b.png")
    d = await _database(client, db, dbws, FILE_SCHEMA, [
        {"title": "r1", "props": {"doc": file_value("a.png", url_a), "open": file_value("b.png", url_b)}},
    ])
    await as_user(client, "kim@example.com")
    assert_not_found(await client.get(url_a))
    assert (await client.get(url_b)).status_code == 200
    schema = {**FILE_SCHEMA, "doc": {**FILE_SCHEMA["doc"], "property_permissions": {
        "default_access": "none", "overrides": [{"type": "user_permission", "user_id": dbws["u2"], "role": "reader"}]}}}
    await set_fields(db, "collection", d["collection"], schema=schema)
    assert (await client.get(url_a)).status_code == 200


async def test_row_rule_file(client, db, dbws, upload_dir):
    s = dbws["space"]
    schema = {"title": {"name": "이름", "type": "title"}, "own": {"name": "담당", "type": "person"}}
    d = await create_database(client, s, dbws["private"], schema=schema, rows=[
        {"title": "r1", "props": {"own": person(dbws["u3"])}}, {"title": "r2", "props": {"own": []}},
    ])
    r1, r2 = d["rows"]
    _, url1 = await uploaded(client, name="r1.png")
    _, url2 = await uploaded(client, name="r2.png")
    for row, url in ((r1, url1), (r2, url2)):
        _, res = await add_image(client, s, row, url)
        assert res.status_code == 200, res.text
    await set_fields(db, "collection", d["collection"],
                     permission_rules=[{"id": "x", "property": "own", "role": "reader"}])
    await as_user(client, "lee@example.com")
    assert (await client.get(url1)).status_code == 200
    assert_not_found(await client.get(url2))


async def test_property_comment_attachment(client, db, dbws, upload_dir):
    s = dbws["space"]
    d = await _database(client, db, dbws, FILE_SCHEMA, [{"title": "r1"}])
    r1 = d["rows"][0]
    _, url_c = await uploaded(client, name="c.png")
    _, url_d = await uploaded(client, name="d.png")
    await add_thread(client, r1, s, [["c.png", [["a", url_c]]]], property_id="doc")
    await add_thread(client, r1, s, [["d.png", [["a", url_d]]]], property_id="open")
    await as_user(client, "kim@example.com")
    assert_not_found(await client.get(url_c))
    assert (await client.get(url_d)).status_code == 200


async def test_trashed_reference(client, db, dbws, upload_dir):
    s = dbws["space"]
    page = await subpage(client, s, dbws["private"])
    await add_permissions(db, page, {"type": "user_permission", "user_id": dbws["u2"], "role": "reader"},
                          {"type": "user_permission", "user_id": dbws["u3"], "role": "read_and_write"})
    _, url = await uploaded(client)
    _, res = await add_image(client, s, page, url)
    assert res.status_code == 200, res.text
    await as_user(client, "kim@example.com")
    assert (await client.get(url)).status_code == 200
    await set_fields(db, "block", page, alive=False)
    assert_not_found(await client.get(url))  # 읽기만 가능한 사람은 휴지통 페이지의 파일을 받지 못한다
    await as_user(client, "lee@example.com")
    assert (await client.get(url)).status_code == 200  # 복원할 수 있는 사람은 받는다


async def test_profile_and_space_icon(client, db, dbws, upload_dir):
    _, photo = await uploaded(client, name="me.png")
    _, icon = await uploaded(client, name="icon.png")
    await set_fields(db, "lit_user", dbws["u1"], profile_photo=photo)
    await set_fields(db, "space", dbws["space"], icon=icon)
    await as_user(client, "park@example.com")  # 워크스페이스 밖
    assert (await client.get(photo)).status_code == 200
    assert_not_found(await client.get(icon))
    await as_user(client, "kim@example.com")  # 멤버
    assert (await client.get(photo)).status_code == 200
    assert (await client.get(icon)).status_code == 200


async def test_private_file_owner_only(client, db, dbws, upload_dir):
    s, page = dbws["space"], dbws["private"]
    stored = await store_bytes(db, "export.png", PNG_1PX, dbws["u1"], s, "image/png", private=True)
    _, res = await add_image(client, s, page, stored.url)
    assert res.status_code == 200, res.text
    await add_permissions(db, page, {"type": "user_permission", "user_id": dbws["u2"], "role": "reader"})
    res = await client.get(stored.url)
    assert res.status_code == 200 and res.content == PNG_1PX
    assert res.headers["cache-control"] == "private, no-store"
    await as_user(client, "kim@example.com")
    assert_not_found(await client.get(stored.url))


async def test_served_headers(client, db, dbws, upload_dir):
    _, html = await uploaded(client, HTML_EVIL, name="evil.html", type="text/html")
    res = await client.get(html)
    assert res.status_code == 200
    assert res.headers["content-type"] == "application/octet-stream"
    assert res.headers["content-disposition"].startswith("attachment;")
    assert "sandbox" in res.headers["content-security-policy"]
    assert res.headers["x-content-type-options"] == "nosniff"
    _, svg = await uploaded(client, SVG_EVIL, name="evil.svg", type="image/svg+xml")
    res = await client.get(svg)
    assert res.headers["content-type"] == "image/svg+xml"
    assert res.headers["content-disposition"].startswith("attachment;")
    assert "sandbox" in res.headers["content-security-policy"]
    _, png = await uploaded(client)
    res = await client.get(png, params={"download": "1"})
    assert res.status_code == 200
    assert res.headers["content-disposition"].startswith("attachment;")
    _, pdf = await uploaded(client, PDF_TINY, name='매출 "최종".pdf', type="application/pdf")
    res = await client.get(pdf)
    assert res.status_code == 200
    assert res.headers["content-type"] == "application/pdf"
    disposition = res.headers["content-disposition"]
    assert disposition.startswith("inline;")
    assert "\r" not in disposition and "\n" not in disposition
    assert disposition.count('"') == 2  # filename="…"의 따옴표 둘뿐: 이름 안의 따옴표는 _
    assert "filename*=UTF-8''%EB%A7%A4%EC%B6%9C%20_%EC%B5%9C%EC%A2%85_.pdf" in disposition


async def test_bad_ids_404(client, db, dbws, upload_dir):
    fid, url = await uploaded(client)
    assert (await client.get("/files/../../etc/passwd")).status_code == 404
    assert_not_found(await client.get("/files/%2e%2e%2fx/a"))
    assert_not_found(await client.get(f"/files/{fid.upper()}/a"))
    assert_not_found(await client.get(f"/files/{new_id()}/a"))
    assert_not_found(await client.get("/files/not-a-uuid"))
    # 줄은 있는데 디스크 파일이 없는 ID
    path_of(upload_root(), fid).unlink()
    assert_not_found(await client.get(url))
    assert_not_found(await client.get(f"/files/{fid}"))
    assert (await client.head(url)).status_code == 404


async def test_many_refs_still_checked(client, db, dbws, upload_dir):
    # 남의 개인 페이지 참조 250개(최근) + 공유 페이지 참조 1개(가장 오래됨): 공유받은 사람은 받을 수 있다
    s = dbws["space"]
    shared = await subpage(client, s, dbws["private"], "공유 페이지")
    await add_permissions(db, shared, {"type": "user_permission", "user_id": dbws["u2"], "role": "reader"})
    _, url = await uploaded(client)
    old, res = await add_image(client, s, shared, url)
    assert res.status_code == 200, res.text
    ops = []
    for _ in range(250):
        ops += image_ops(s, dbws["private"], url)[1]
    res = await apply(client, tx(*ops))
    assert res.status_code == 200, res.text
    await db.execute(update(file_refs).where(file_refs.c.record_id == old).values(created_time=1))
    await db.commit()
    await as_user(client, "kim@example.com")
    res = await client.get(url)
    assert res.status_code == 200 and res.content == PNG_1PX


async def test_notification_keeps_no_access(client, db, dbws, upload_dir):
    # 알림(받는 사람 소유)에 댓글 미리보기로 들어간 파일 주소는 참조가 되지 않는다: 페이지 권한을 잃으면 받지 못한다
    from sqlalchemy import select

    from tests.comment_fixtures import mention

    s, page = dbws["space"], dbws["private"]
    fid, url = await uploaded(client)
    _, res = await add_image(client, s, page, url)
    assert res.status_code == 200, res.text
    before = (await get_record(db, "block", page)).get("permissions")
    await add_permissions(db, page, {"type": "user_permission", "user_id": dbws["u3"], "role": "reader"})
    _, cid = await add_thread(client, page, s, [[f"이 파일 {url} 봐 주세요 "], *mention(dbws["u3"])])
    res = await call(client, "notifyComment", {"commentId": cid})
    assert res.status_code == 200 and res.json() == {"notified": 1}, res.text
    await as_user(client, "lee@example.com")
    assert (await client.get(url)).status_code == 200
    await set_fields(db, "block", page, permissions=before)
    assert_not_found(await client.get(url))
    rows = (await db.execute(select(file_refs.c.tbl).where(file_refs.c.file_id == fid))).scalars().all()
    assert "notification" not in rows and rows
