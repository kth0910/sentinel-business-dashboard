import httpx
from fastapi import FastAPI

from app.main import mount_web


async def test_web_dist_serves_files_spa_fallback_and_not_api(tmp_path) -> None:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>index</html>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("js", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("secret", encoding="utf-8")

    app = FastAPI()

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    mount_web(app, dist)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        assert (await c.get("/assets/app.js")).text == "js"
        assert (await c.get("/")).text == "<html>index</html>"
        assert (await c.get("/some-page-id")).text == "<html>index</html>"
        assert (await c.get("/api/health")).json() == {"status": "ok"}
        assert (await c.get("/api/missing")).status_code == 404
        assert (await c.get("/files/")).status_code == 404  # 파일 경로는 화면으로 넘기지 않는다
        assert (await c.get("/admin/foo")).status_code == 404  # 운영 대시보드 경로도
        assert "secret" not in (await c.get("/..%2Fsecret.txt")).text
