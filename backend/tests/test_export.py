"""내보내기 RPC(원본 export.ts의 startPageExport·exportWorkspace)와 7일 만료."""
import io
import zipfile
from urllib.parse import quote

import pytest

from app.files.rules import file_id_from_url
from app.files.store import file_row
from app.notifications.notify import notifications_of
from app.notifications.scheduler import get_job
from app.records.store import get_record, new_id
from app.transfer import exports, limits
from tests.db_fixtures import add_permissions, create_database, dbws, set_fields, text  # noqa: F401
from tests.file_fixtures import PNG_1PX, upload, upload_dir  # noqa: F401
from tests.members_fixtures import as_user, call, hooks, mws  # noqa: F401
from tests.test_apply_changes import apply, op, tx
from tests.test_move_to_space import _page


@pytest.fixture(autouse=True)
def _workspace_export_enabled(monkeypatch):
    """워크스페이스 전체 내보내기는 사용자 결정으로 막혀 있다(test_deletion_disabled). 여기서는 경로 자체를 검사한다."""
    monkeypatch.setattr(exports, "WORKSPACE_EXPORT_ENABLED", True)


@pytest.fixture(autouse=True)
def _fresh_limits():
    limits.reset_limits()
    yield
    limits.reset_limits()


async def _download(client, url: str) -> bytes:
    res = await client.get(url)
    assert res.status_code == 200, res.text
    return res.content


def _unzip(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {n: z.read(n) for n in z.namelist()}


async def _add_text(client, space_id, parent_id, body, parent_table="block"):
    bid = new_id()
    res = await apply(client, tx(
        op("block", bid, [], "set", {"id": bid, "type": "text", "properties": {"title": body}, "parent_id": parent_id,
                                     "parent_table": parent_table, "alive": True, "space_id": space_id}, space_id=space_id),
        op("block", parent_id, ["content"], "listAfter", {"id": bid}, space_id=space_id),
    ))
    assert res.status_code == 200, res.text
    return bid


async def _tree(client, db, w):
    """P(굵은 글) ─ 하위 ─ 비밀(공유 끊음, 홍길동만) ─ 데이터베이스(급여는 접근 없음, 행1에 본문)."""
    p = await _page(client, w["space"], w["private"], "보고서")
    await _add_text(client, w["space"], p, [["중요", [["b"]]], [" 내용"]])
    sub = await _page(client, w["space"], p, "하위")
    secret = await _page(client, w["space"], p, "비밀")
    schema = {"title": {"name": "이름", "type": "title"},
              "pay": {"name": "급여", "type": "number", "property_permissions": {"default_access": "none"}},
              "memo": {"name": "메모", "type": "text"}}
    d = await create_database(client, w["space"], p, schema=schema, rows=[
        {"title": "행1", "props": {"pay": text("900"), "memo": text("공개 메모")}}, {"title": "행2"}])
    await _add_text(client, w["space"], d["rows"][0], text("행 본문"))
    await set_fields(db, "block", secret, permissions_unlinked=True,
                     permissions=[{"type": "user_permission", "user_id": w["u1"], "role": "editor"}])
    # 편집 권한(전체 권한이 아니므로 속성 권한이 적용된다)
    await add_permissions(db, p, {"type": "user_permission", "user_id": w["u2"], "role": "read_and_write"})
    return {"p": p, "sub": sub, "secret": secret, "db": d}


async def test_page_export_markdown_redacts(client, db, dbws, upload_dir):
    w = dbws
    t = await _tree(client, db, w)
    await as_user(client, "kim@example.com")
    res = await call(client, "startPageExport", {"block": {"id": t["p"]}, "recursive": True,
                                                 "exportOptions": {"exportType": "markdown", "collectionViewExportType": "all"}})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["url"] == body["exportURL"] and body["fileName"].endswith(".zip")
    files = _unzip(await _download(client, body["url"]))
    names = list(files)
    root = next(n for n in names if n.startswith("보고서 ") and n.endswith(".md"))
    md = files[root].decode()
    assert md.startswith("# 보고서") and "**중요** 내용" in md and "[하위](" in md
    assert any(n.endswith(".md") and "/하위 " in n for n in names)
    csv_name = next(n for n in names if n.endswith(".csv"))
    csv = files[csv_name].decode("utf-8-sig")
    assert csv.splitlines()[0] == "이름,메모" and "공개 메모" in csv and "900" not in csv and "급여" not in csv
    assert any("행1" in n and n.endswith(".md") for n in names) and not any("행2" in n for n in names)
    assert all("비밀" not in n for n in names) and all(b"\xeb\xb9\x84\xeb\xb0\x80" not in v for v in files.values())  # "비밀"
    # 결과는 만든 사람만 내려받는다
    await as_user(client, "hong@example.com")
    assert (await client.get(body["url"])).status_code in (403, 404)
    row = await file_row(db, file_id_from_url(body["url"]))
    assert row["private"] and row["user_id"] == w["u2"]
    assert await get_job(db, f"export-expire:{row['id']}") is not None


async def test_page_export_skips_database_templates(client, db, dbws, upload_dir):
    w = dbws
    p = await _page(client, w["space"], w["private"], "목록 페이지")
    d = await create_database(client, w["space"], p, rows=[{"title": "진짜 행"}, {"title": "서식 행"}, {"title": "옛 서식"}])
    await _add_text(client, w["space"], d["rows"][1], text("서식 본문"))
    await _add_text(client, w["space"], d["rows"][2], text("옛 서식 본문"))
    await set_fields(db, "block", d["rows"][1], is_template=True)
    await set_fields(db, "collection", d["collection"], template_pages=[d["rows"][2]])
    res = await call(client, "startPageExport", {"blockId": p, "recursive": True, "format": "markdown"})
    assert res.status_code == 200, res.text
    files = _unzip(await _download(client, res.json()["url"]))
    blob = "".join(n for n in files) + "".join(v.decode("utf-8-sig") for v in files.values())
    assert "진짜 행" in blob and "서식 행" not in blob and "옛 서식" not in blob


async def test_page_export_html_single_file_and_files(client, db, dbws, upload_dir):
    w = dbws
    p = await _page(client, w["space"], w["private"], "그림 <b>페이지</b>")
    up = await upload(client, PNG_1PX, name="사진.png", type="image/png", space_id=w["space"])
    src = up.json()["url"]
    img = new_id()
    res = await apply(client, tx(
        op("block", img, [], "set", {"id": img, "type": "image", "properties": {"source": [[src]]}, "format": {"display_source": src},
                                     "parent_id": p, "parent_table": "block", "alive": True, "space_id": w["space"]}, space_id=w["space"]),
        op("block", p, ["content"], "listAfter", {"id": img}, space_id=w["space"]),
    ))
    assert res.status_code == 200, res.text
    res = await call(client, "startPageExport", {"blockId": p, "format": "html"})
    assert res.status_code == 200, res.text
    assert res.json()["fileName"].endswith(".html")
    html = (await _download(client, res.json()["url"])).decode()
    assert "<h1 class=\"page-title\">그림 &lt;b&gt;페이지&lt;/b&gt;</h1>" in html and "<script" not in html
    # 파일 포함: ZIP 안에 그림 바이트, 문서는 상대 경로로 가리킨다
    res = await call(client, "startPageExport", {"block": {"id": p}, "exportOptions": {"exportType": "html", "includeContents": "everything"}})
    assert res.status_code == 200, res.text
    files = _unzip(await _download(client, res.json()["url"]))
    pic = next(n for n in files if n.endswith("사진.png"))
    assert files[pic] == PNG_1PX
    page_html = next(v for n, v in files.items() if n.endswith(".html")).decode()
    assert quote("사진.png") in page_html and "/files/" not in page_html
    # PDF는 화면이 인쇄로 내보낸다
    assert (await call(client, "startPageExport", {"blockId": p, "format": "pdf"})).status_code == 501


async def test_export_policy(client, db, dbws, upload_dir, monkeypatch):
    w = dbws
    p = await _page(client, w["space"], w["private"], "정책")
    await add_permissions(db, p, {"type": "user_permission", "user_id": w["u2"], "role": "read_and_write"},
                          {"type": "user_permission", "user_id": w["u4"], "role": "read_and_write"})
    assert (await call(client, "startPageExport", {"blockId": new_id()})).status_code == 404
    space = await get_record(db, "space", w["space"])
    await set_fields(db, "space", w["space"], disable_export=True)
    # 소유자는 꺼져 있어도 내보낼 수 있다
    assert (await call(client, "startPageExport", {"blockId": p})).status_code == 200
    await as_user(client, "kim@example.com")
    res = await call(client, "startPageExport", {"blockId": p})
    assert res.status_code == 403 and "꺼져" in res.json()["message"]
    assert (await call(client, "exportWorkspace", {"spaceId": w["space"]})).status_code == 403
    await set_fields(db, "space", w["space"], disable_export=space.get("disable_export", False))
    assert (await call(client, "startPageExport", {"blockId": p})).status_code == 200
    # 게스트(박민수)는 전체 권한이 있어야 한다
    await as_user(client, "park@example.com")
    res = await call(client, "startPageExport", {"blockId": p})
    assert res.status_code == 403 and "게스트" in res.json()["message"]
    # 1분 횟수 제한
    await as_user(client, "kim@example.com")
    monkeypatch.setattr(exports, "EXPORTS_PER_MINUTE", 1)
    assert (await call(client, "startPageExport", {"blockId": p})).status_code == 429


async def test_export_result_removed_when_finish_fails(client, db, dbws, upload_dir, monkeypatch):
    w = dbws
    await _page(client, w["space"], w["private"], "메모")
    stored: list = []
    real_pack = exports._pack

    async def pack(*a, **k):
        stored.append(await real_pack(*a, **k))
        return stored[-1]

    async def broken(*a, **k):
        raise RuntimeError("알림 실패")

    monkeypatch.setattr(exports, "_pack", pack)
    monkeypatch.setattr(exports, "push_notification", broken)
    res = await call(client, "exportWorkspace", {"spaceId": w["space"], "format": "markdown"})
    assert res.status_code == 500
    assert stored and await file_row(db, file_id_from_url(stored[0].url)) is None


async def test_export_workspace_and_expire(client, db, dbws, upload_dir):
    w = dbws
    await _page(client, w["space"], w["private"], "개인 메모")
    assert (await call(client, "exportWorkspace", {"spaceId": w["space"], "format": "pdf"})).status_code == 403
    res = await call(client, "exportWorkspace", {"spaceId": w["space"], "format": "markdown"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["filename"].startswith("Export-") and body["filename"].endswith(".zip")
    files = _unzip(await _download(client, body["url"]))
    assert any(n.startswith("Private/") and "개인 메모" in n for n in files)
    notes = [n for n in await notifications_of(db, w["u1"], w["space"]) if n.get("type") == "export_completed"]
    assert notes and notes[0]["activity"]["url"] == body["url"] and notes[0]["activity"]["expires"] > 0
    fid = file_id_from_url(body["url"])
    job = await get_job(db, f"export-expire:{fid}")
    assert job and job.kind == "export_expire"
    # 만료: 줄과 바이트가 지워진다
    await exports._expire(db, {"fileId": fid}, job)
    assert await file_row(db, fid) is None
    assert (await client.get(body["url"])).status_code == 404
    # 멤버가 아니면 403
    await as_user(client, "park@example.com")
    assert (await call(client, "exportWorkspace", {"spaceId": w["space"]})).status_code == 403
