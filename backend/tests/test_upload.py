# 업로드 경로(POST /api/upload): 본문 바이트를 디스크에 저장하고 files 표에 메타데이터를 남긴다.
# 크기·합계 상한, 로그인, 다른 사이트 요청 거절, 형식 확인, 이름 정리를 본다.
import hashlib
import subprocess
import sys

from sqlalchemy import create_engine, func, select, text as sql

from app.config import get_settings
from app.files.store import files, store_bytes
from app.main import app
from app.rpc.router import SESSION_COOKIE
from tests.file_fixtures import (
    HTML_EVIL,
    JPEG_TINY,
    PNG_1PX,
    files_url,
    stored_files,
    upload,
    upload_dir,  # noqa: F401  (픽스처)
)
from tests.members_fixtures import as_user, call, mws  # noqa: F401


async def _row(db, file_id):
    return (await db.execute(select(files).where(files.c.id == file_id))).mappings().first()


async def _count(db):
    return await db.scalar(select(func.count()).select_from(files))


async def test_upload_image(client, db, mws, upload_dir):
    res = await upload(client, PNG_1PX, name="표지.png", space_id=mws["space"])
    assert res.status_code == 200, res.text
    body = res.json()
    assert set(body) == {"url", "id", "name", "size", "mime"}
    fid = body["id"]
    assert body["url"] == f"/files/{fid}/%ED%91%9C%EC%A7%80.png" == files_url(res)
    assert body["name"] == "표지.png"
    assert body["size"] == len(PNG_1PX)
    assert body["mime"] == "image/png"
    assert (upload_dir / fid[:2] / fid).read_bytes() == PNG_1PX
    row = await _row(db, fid)
    assert row["space_id"] == mws["space"]
    assert row["user_id"] == mws["u1"]
    assert row["sha256"] == hashlib.sha256(PNG_1PX).hexdigest()
    assert row["size"] == len(PNG_1PX)
    assert row["mime"] == "image/png"
    assert row["private"] is False and row["render"] is False
    assert row["created_time"] > 0
    assert stored_files(upload_dir) == [upload_dir / fid[:2] / fid]  # tmp/에 남은 파일 없음


async def test_upload_space_only_for_members(client, db, mws, upload_dir):
    await as_user(client, "kim@example.com")
    other = (await call(client, "createWorkspace", {"name": "다른 팀"})).json()["spaceId"]
    await as_user(client, "hong@example.com")
    res = await upload(client, space_id=other)
    assert res.status_code == 200, res.text
    assert (await _row(db, res.json()["id"]))["space_id"] is None
    res = await upload(client, space_id="없는-공간")
    assert res.status_code == 200
    assert (await _row(db, res.json()["id"]))["space_id"] is None


async def test_upload_sniffs(client, db, mws, upload_dir):
    res = await upload(client, HTML_EVIL, name="a.png", type="image/png")
    assert res.status_code == 200
    assert res.json()["mime"] == "application/octet-stream"
    assert (await _row(db, res.json()["id"]))["mime"] == "application/octet-stream"
    res = await upload(client, JPEG_TINY, name="x.jpg", type="")
    assert res.json()["mime"] == "image/jpeg"
    # type 쿼리가 없으면 Content-Type 헤더를 본다(원본과 같음)
    res = await upload(client, JPEG_TINY, name="x.bin", type=None, headers={"Content-Type": "image/jpeg"})
    assert res.json()["mime"] == "image/jpeg"


async def test_upload_too_large(client, db, mws, upload_dir, monkeypatch):
    monkeypatch.setattr(get_settings(), "upload_max_bytes", 1000)
    res = await upload(client, b"\x00" * 1001, name="big.bin", type="application/octet-stream")
    assert res.status_code == 413
    body = res.json()
    assert set(body) == {"errorId", "name", "message"}
    assert "너무 큽니다" in body["message"]
    assert await _count(db) == 0
    assert stored_files(upload_dir) == []
    res = await upload(client, b"\x00" * 1000, name="ok.bin", type="application/octet-stream")
    assert res.status_code == 200


async def _chunks(total, size=250):
    sent = 0
    while sent < total:
        n = min(size, total - sent)
        yield b"\x00" * n
        sent += n


async def test_lying_content_length(client, db, mws, upload_dir, monkeypatch):
    monkeypatch.setattr(get_settings(), "upload_max_bytes", 1000)
    # Content-Length를 작게 속이고 더 많이 보낸다
    res = await client.post(
        "/api/upload", params={"name": "x.bin"}, content=_chunks(2000), headers={"Content-Length": "10"}
    )
    assert res.status_code == 413
    assert "너무 큽니다" in res.json()["message"]
    # Content-Length 없이(조각 전송) 보낸다
    res = await client.post("/api/upload", params={"name": "x.bin"}, content=_chunks(2000))
    assert res.status_code == 413
    assert await _count(db) == 0
    assert stored_files(upload_dir) == []


async def test_user_quota(client, db, mws, upload_dir, monkeypatch):
    monkeypatch.setattr(get_settings(), "upload_user_quota_bytes", 1500)
    res = await upload(client, b"\x01" * 1000, name="a.bin", type="application/octet-stream")
    assert res.status_code == 200
    res = await upload(client, b"\x01" * 1000, name="b.bin", type="application/octet-stream")
    assert res.status_code == 413
    assert res.json()["message"] == "올릴 수 있는 용량을 넘었습니다."
    # Content-Length 없이 보내도 합계를 넘으면 거절하고 디스크에 남지 않는다
    res = await client.post("/api/upload", params={"name": "c.bin"}, content=_chunks(1000))
    assert res.status_code == 413
    assert res.json()["message"] == "올릴 수 있는 용량을 넘었습니다."
    assert await _count(db) == 1
    assert len(stored_files(upload_dir)) == 1
    await as_user(client, "kim@example.com")
    res = await upload(client, b"\x01" * 1000, name="a.bin", type="application/octet-stream")
    assert res.status_code == 200


async def test_quota_zero_is_unlimited(client, db, mws, upload_dir, monkeypatch):
    monkeypatch.setattr(get_settings(), "upload_user_quota_bytes", 0)
    for _ in range(2):
        assert (await upload(client, b"\x01" * 1000, name="a.bin", type=None)).status_code == 200


async def test_disk_space_low(client, db, mws, upload_dir, monkeypatch):
    monkeypatch.setattr(get_settings(), "upload_min_free_bytes", 1 << 62)
    res = await upload(client)
    assert res.status_code == 413
    assert res.json()["message"] == "저장 공간이 부족합니다. 관리자에게 문의하세요."
    assert await _count(db) == 0


async def test_upload_requires_login(client, db, mws, upload_dir):
    client.cookies.clear()
    res = await upload(client)
    assert res.status_code == 401
    assert res.json()["message"] == "로그인이 필요합니다."
    assert await _count(db) == 0
    assert stored_files(upload_dir) == []


async def test_cross_site_upload_blocked(client, db, mws, upload_dir):
    res = await upload(client, headers={"Sec-Fetch-Site": "cross-site"})
    assert res.status_code == 403
    assert res.json()["message"] == "다른 사이트에서 보낸 요청은 받을 수 없습니다."
    assert (await upload(client, headers={"Sec-Fetch-Site": "same-site"})).status_code == 403
    assert (await upload(client, headers={"Origin": "https://evil.example"})).status_code == 403
    assert (await upload(client, headers={"Origin": "null"})).status_code == 403
    assert await _count(db) == 0
    assert (await upload(client, headers={"Origin": "http://test"})).status_code == 200
    assert (await upload(client, headers={"Sec-Fetch-Site": "same-origin", "Origin": "http://test"})).status_code == 200
    assert (await upload(client, headers={"Sec-Fetch-Site": "none"})).status_code == 200
    assert (await upload(client)).status_code == 200


async def test_dev_loopback_origin(client, db, mws, upload_dir, monkeypatch):
    # Vite 개발 서버가 Host를 API 루프백 주소로 바꿔 넘기는 경우: 개발에서만 루프백끼리 같은 앱으로 본다
    headers = {"Origin": "http://localhost:5173", "Host": "127.0.0.1:8000"}
    assert (await upload(client, headers=headers)).status_code == 200
    assert (await upload(client, headers={"Origin": "http://localhost:5173", "Host": "intra.example"})).status_code == 403
    monkeypatch.setattr(get_settings(), "app_env", "production")
    assert (await upload(client, headers=headers)).status_code == 403


async def test_name_cleaned(client, db, mws, upload_dir):
    res = await upload(client, name="../../x.png")
    assert res.status_code == 200
    body = res.json()
    assert body["name"] == "__.._x.png"
    fid = body["id"]
    assert stored_files(upload_dir) == [upload_dir / fid[:2] / fid]
    assert (await _row(db, fid))["name"] == "__.._x.png"
    res = await upload(client, name=None)
    assert res.json()["name"] == "file"


async def test_client_disconnect_leaves_nothing(client, db, mws, upload_dir):
    token = client.cookies.get(SESSION_COOKIE)
    messages = [
        {"type": "http.request", "body": b"\x89PNG\r\n\x1a\n", "more_body": True},
        {"type": "http.disconnect"},
    ]
    sent = []

    async def receive():
        return messages.pop(0) if messages else {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
        "path": "/api/upload", "raw_path": b"/api/upload", "root_path": "", "query_string": b"name=a.png&type=image/png",
        "headers": [(b"host", b"test"), (b"cookie", f"{SESSION_COOKIE}={token}".encode())],
        "client": ("127.0.0.1", 1), "server": ("test", 80),
    }
    await app(scope, receive, send)
    assert await _count(db) == 0
    assert stored_files(upload_dir) == []


async def test_store_bytes_private(db, mws, upload_dir):
    stored = await store_bytes(db, "e.zip", b"PK\x03\x04..", mws["u1"], None, "application/zip", private=True)
    assert stored.mime == "application/zip"
    assert stored.url == f"/files/{stored.id}/e.zip"
    row = await _row(db, stored.id)
    assert row["private"] is True and row["render"] is False
    assert row["space_id"] is None
    assert (upload_dir / stored.id[:2] / stored.id).read_bytes() == b"PK\x03\x04.."
    assert stored_files(upload_dir) == [upload_dir / stored.id[:2] / stored.id]


async def test_store_helpers(db, mws, upload_dir):
    from app.files.store import file_row, read_stored_file, used_bytes

    a = await store_bytes(db, "a.txt", b"hello", mws["u1"], mws["space"], "text/plain")
    p = await store_bytes(db, "p.zip", b"PK..", mws["u1"], None, "application/zip", private=True)
    assert await used_bytes(db, mws["u1"]) == 5 + 4
    assert await used_bytes(db, mws["u2"]) == 0
    row = await file_row(db, a.id)
    assert row["name"] == "a.txt" and row["mime"] == "text/plain" and row["space_id"] == mws["space"]
    for bad in ("../x", a.id.upper(), "", f"{a.id}\n"):
        assert await file_row(db, bad) is None
    assert await read_stored_file(db, a.url, mws["u1"]) == ("a.txt", "text/plain", b"hello")
    assert await read_stored_file(db, a.id, mws["u1"]) == ("a.txt", "text/plain", b"hello")
    assert await read_stored_file(db, a.url, mws["u2"]) is None
    assert await read_stored_file(db, a.url, mws["u2"], any_user=True) == ("a.txt", "text/plain", b"hello")
    assert await read_stored_file(db, p.url, mws["u2"], any_user=True) is None  # 내보내기는 올린 사람만
    assert await read_stored_file(db, p.url, mws["u1"]) == ("p.zip", "application/zip", b"PK..")
    assert await read_stored_file(db, "https://example.com/x.png", mws["u1"]) is None
    (upload_dir / a.id[:2] / a.id).unlink()
    assert await read_stored_file(db, a.url, mws["u1"]) is None  # 줄은 있는데 파일이 없으면 없는 것


def test_migration_creates_files(test_database_url_env):
    r = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], env=test_database_url_env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    engine = create_engine(get_settings().test_database_url)
    try:
        with engine.connect() as conn:
            cols = {r[0]: r[1] for r in conn.execute(sql(
                "SELECT column_name, is_nullable FROM information_schema.columns WHERE table_name = 'files'"
            ))}
            assert set(cols) == {"id", "space_id", "user_id", "name", "mime", "size", "sha256", "created_time", "private", "render"}
            assert cols["space_id"] == "YES" and cols["user_id"] == "NO"
            names = {r[0] for r in conn.execute(sql("SELECT indexname FROM pg_indexes WHERE tablename = 'files'"))}
            assert {"ix_files_user_id", "ix_files_created_time"} <= names
    finally:
        engine.dispose()
    r = subprocess.run([sys.executable, "-m", "alembic", "downgrade", "base"], env=test_database_url_env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


async def test_no_transaction_while_receiving(client, db, mws, upload_dir):
    # 본문을 받는 동안 세션은 트랜잭션 밖이다(사전 검사의 읽기 트랜잭션이 연결을 붙잡고 있지 않음).
    # client 픽스처는 경로와 같은 db 세션을 쓰므로, 본문 조각을 내줄 때마다 그 세션 상태를 적어 둔다.
    seen = []

    async def body():
        for _ in range(4):
            seen.append(db.in_transaction())
            yield b"\x00" * 100

    res = await client.post(
        "/api/upload", params={"name": "a.bin", "type": "application/octet-stream", "spaceId": mws["space"]},
        content=body(),
    )
    assert res.status_code == 200, res.text
    assert seen == [False, False, False, False]
    assert (await _row(db, res.json()["id"]))["space_id"] == mws["space"]  # 사전 검사(멤버 확인)는 그대로 됨


async def test_fsync_off_event_loop(client, db, mws, upload_dir, monkeypatch):
    # 50MB 파일의 fsync가 이벤트 루프를 막지 않도록 다른 스레드에서 돈다(그리고 DB 줄을 쓰기 전에 끝난다)
    import os
    import threading

    import app.files.store as store

    calls: list[tuple[bool, int]] = []
    real = os.fsync

    async def rows():
        return await _count(db)

    def spy(fd):
        calls.append((threading.current_thread() is threading.main_thread(), fd))
        real(fd)

    monkeypatch.setattr(store.os, "fsync", spy)
    before = await rows()
    stored = await store_bytes(db, "a.png", PNG_1PX, mws["u1"], None, "image/png")
    assert stored.id and await rows() == before + 1
    assert calls and not any(on_main for on_main, _ in calls)
