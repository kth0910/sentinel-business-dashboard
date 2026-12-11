from app.admin.routes import PAGE
from app.auth.users import create_user
from app.config import get_settings

TEST_IP = "127.0.0.1"  # httpx ASGITransport가 넣는 클라이언트 주소


async def test_admin_hidden_from_other_ips(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "admin_allow_ips", "115.144.217.117")
    for path in ("/admin", "/admin/api/stats", "/admin/foo"):
        assert (await client.get(path)).status_code == 404, path


async def test_admin_ignores_forwarded_header(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "admin_allow_ips", "115.144.217.117")
    res = await client.get("/admin/api/stats", headers={"X-Forwarded-For": "115.144.217.117"})
    assert res.status_code == 404


async def test_admin_stats_for_allowed_ip(client, db, monkeypatch):
    monkeypatch.setattr(get_settings(), "admin_allow_ips", f"10.0.0.1, {TEST_IP}")
    await create_user(db, "a@example.com", "가", None)
    await db.commit()
    res = await client.get("/admin/api/stats")
    assert res.status_code == 200, res.text
    data = res.json()
    assert set(data) == {"generatedAt", "totals", "activeUsers7d", "activeUsers30d", "dau", "topEvents", "system"}
    assert set(data["totals"]) == {"users", "workspaces", "pages", "files", "fileBytes", "activeSessions"}
    assert set(data["system"]) == {"dbBytes", "diskFreeBytes", "diskTotalBytes"}
    assert data["totals"]["users"] == 1
    assert len(data["dau"]) == 30 and data["dau"] == sorted(data["dau"], key=lambda d: d["date"])
    assert data["system"]["dbBytes"] > 0
    assert (await client.get("/admin/foo")).status_code == 404
    if PAGE.is_file():  # 화면 파일은 따로 만든다
        page = await client.get("/admin")
        assert page.status_code == 200 and page.headers["cache-control"] == "no-cache"
