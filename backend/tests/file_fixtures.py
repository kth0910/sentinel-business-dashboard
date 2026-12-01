"""업로드 테스트 도우미(수집 대상 아님): 임시 업로드 디렉터리, 업로드 호출, 작은 표본 파일."""
from pathlib import Path

import httpx
import pytest

from app.config import get_settings

# 1×1 투명 PNG
PNG_1PX = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d4944415478da63f8ffff3f0005fe02fea7d6a4b80000000049454e44ae426082"
)
# JPEG 머리(SOI + JFIF APP0) — 형식 확인에는 앞부분만 쓴다
JPEG_TINY = bytes.fromhex("ffd8ffe000104a46494600010100000100010000ffd9")
PDF_TINY = b"%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n"
HTML_EVIL = b"<html><script>alert(1)</script>"
SVG_EVIL = b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"><script>alert(1)</script></svg>'


@pytest.fixture
def upload_dir(tmp_path, monkeypatch) -> Path:
    """설정의 업로드 디렉터리를 테스트마다 새 임시 디렉터리로 바꾼다."""
    root = tmp_path / "uploads"
    monkeypatch.setattr(get_settings(), "upload_dir", str(root))
    return root


async def upload(
    client: httpx.AsyncClient,
    data=PNG_1PX,
    *,
    name: str | None = "a.png",
    type: str | None = "image/png",
    space_id: str | None = None,
    headers: dict | None = None,
) -> httpx.Response:
    """원본 화면 lib/api.ts uploadFile처럼 이름·형식은 쿼리로, 파일 바이트는 본문 그대로 보낸다."""
    params = {}
    if name is not None:
        params["name"] = name
    if type is not None:
        params["type"] = type
    if space_id is not None:
        params["spaceId"] = space_id
    return await client.post("/api/upload", params=params, content=data, headers=headers)


def files_url(resp: httpx.Response) -> str:
    """업로드 응답의 `/files/<id>/<이름>` 주소."""
    return resp.json()["url"]


def stored_files(root: Path) -> list[Path]:
    """업로드 디렉터리 아래에 남은 모든 파일(임시 파일 포함)."""
    return [p for p in root.rglob("*") if p.is_file()] if root.exists() else []
