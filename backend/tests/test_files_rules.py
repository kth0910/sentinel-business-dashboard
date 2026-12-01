# 원본 content/files.ts 규칙(cleanFileName, cleanMime, mimeFor, fileIdFromUrl, fileHeaders)을 옮긴 테스트와
# 이 저장소에서 더한 형식 확인(sniff)·디스크 경로(path_of) 규칙.
from pathlib import Path

import pytest

from app.config import Settings
from app.files.rules import (
    clean_file_name,
    clean_mime,
    decide_mime,
    file_headers,
    file_id_from_url,
    file_ids_in,
    mime_for,
    path_of,
    sniff,
)

A = "0f8fad5b-d9cb-469f-a165-70867728950e"
B = "7c9e6679-7425-40de-944b-e07fc1f90ae7"

PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
MP4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2"
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
HTML = b"<html><script>alert(1)</script></html>"


def test_clean_file_name():
    assert clean_file_name("../../etc/passwd") == "__.._etc_passwd"
    assert clean_file_name('a"b<c>.png') == "a_b_c_.png"
    assert clean_file_name("보고서\r\n.pdf") == "보고서__.pdf"
    assert clean_file_name("a\\b\x7f.txt") == "a_b_.txt"
    assert clean_file_name("") == "file"
    assert clean_file_name(None) == "file"
    assert clean_file_name("   ") == "file"
    assert clean_file_name("x" * 300) == "x" * 200
    assert clean_file_name("회의록 최종.docx") == "회의록 최종.docx"


def test_clean_mime():
    assert clean_mime("Image/PNG; charset=x") == "image/png"
    assert clean_mime("text/html\r\nX: y") == "application/octet-stream"
    assert clean_mime("image/png\n") == "image/png"  # 원본처럼 앞뒤 공백(줄바꿈 포함)은 잘라 낸다
    assert clean_mime("image/png\nx") == "application/octet-stream"
    assert clean_mime(None) == "application/octet-stream"
    assert clean_mime("") == "application/octet-stream"
    assert clean_mime("nonsense") == "application/octet-stream"
    assert clean_mime(" video/mp4 ") == "video/mp4"


def test_mime_for():
    assert mime_for("a.PNG") == "image/png"
    assert mime_for("a.jpg") == "image/jpeg"
    assert mime_for("a.mp4") == "video/mp4"
    assert mime_for("a.mov") == "video/quicktime"
    assert mime_for("a.mp3") == "audio/mpeg"
    assert mime_for("a.ico") == "image/x-icon"
    assert mime_for("noext") == "application/octet-stream"
    assert mime_for("a.unknown") == "application/octet-stream"


def test_sniff():
    assert sniff(PNG) == "image/png"
    assert sniff(JPEG) == "image/jpeg"
    assert sniff(b"GIF89a\x01\x00") == "image/gif"
    assert sniff(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == "image/webp"
    assert sniff(b"RIFF\x00\x00\x00\x00WAVEfmt ") == "audio/wav"
    assert sniff(b"%PDF-1.7\n") == "application/pdf"
    assert sniff(MP4) == "video/mp4"
    assert sniff(b"\x00\x00\x00\x1cftypavif\x00\x00\x00\x00") == "image/avif"
    assert sniff(b"\x1a\x45\xdf\xa3\x01\x00\x00\x00webm") == "video/webm"
    assert sniff(b"OggS\x00\x02") == "audio/ogg"
    assert sniff(b"ID3\x04\x00") == "audio/mpeg"
    assert sniff(b"\xff\xfb\x90\x64") == "audio/mpeg"  # MPEG-1 레이어 III 128kbps 44.1kHz
    assert sniff(b"\xff\xf1\x50\x80") == "audio/aac"  # ADTS
    # 동기 비트만 맞는 것: UTF-16LE BOM 글자, FF로 채운 바이트, 예약값(비트레이트 1111, 표본 빈도 11, 버전 01)
    for not_audio in (b"\xff\xfe<\x00h\x00", b"\xff\xfeH\x00i\x00", b"\xff\xff\xff\xff",
                      b"\xff\xfb\xf0\x00", b"\xff\xfb\x9c\x00", b"\xff\xeb\x90\x00"):
        assert sniff(not_audio) is None, not_audio
    assert sniff(b"fLaC\x00\x00") == "audio/flac"
    assert sniff(HTML) is None
    assert sniff(b"") is None


def test_sniff_overrides_claimed_type():
    assert decide_mime("image/png", "a.png", PNG) == "image/png"
    # 형식을 속인 HTML: 브라우저가 그 자리에서 보여 주는 형식이 아니게 바꾼다
    assert decide_mime("image/png", "a.png", HTML) == "application/octet-stream"
    assert decide_mime("image/png", "a.png", JPEG) == "image/jpeg"
    assert decide_mime("image/jpg", "a.jpg", JPEG) == "image/jpeg"
    assert decide_mime("", "a.pdf", b"%PDF-1.7\n%\xe2\xe3") == "application/pdf"
    assert decide_mime(None, "a.pdf", HTML) == "application/octet-stream"
    assert decide_mime("video/mp4", "a.mp4", MP4) == "video/mp4"
    assert decide_mime("video/quicktime", "a.mov", MP4) == "video/quicktime"
    assert decide_mime("image/svg+xml", "a.svg", SVG) == "image/svg+xml"
    assert decide_mime("text/plain", "a.txt", b"hello") == "text/plain"
    assert decide_mime("text/html", "a.html", HTML) == "text/html"
    assert decide_mime("", "x.unknown", b"hello") == "application/octet-stream"
    assert decide_mime("Application/PDF; x=y", "a.bin", b"%PDF-1.4") == "application/pdf"


def _disposition_kind(headers):
    return headers["Content-Disposition"].split(";", 1)[0]


def test_headers_by_type():
    h = file_headers("a.png", "image/png")
    assert _disposition_kind(h) == "inline"
    assert h["Content-Type"] == "image/png"
    assert "sandbox" in h["Content-Security-Policy"]
    assert h["X-Content-Type-Options"] == "nosniff"
    assert h["Cache-Control"] == "private, max-age=3600"

    h = file_headers("a.pdf", "application/pdf")
    assert _disposition_kind(h) == "inline"
    assert "Content-Security-Policy" not in h

    h = file_headers("a.txt", "text/plain")
    assert _disposition_kind(h) == "inline"
    assert h["Content-Type"] == "text/plain; charset=utf-8"

    h = file_headers("a.html", "text/html")
    assert _disposition_kind(h) == "attachment"
    assert h["Content-Type"] == "application/octet-stream"
    assert h["Content-Security-Policy"] == "sandbox; default-src 'none'; style-src 'unsafe-inline'"
    assert h["X-Content-Type-Options"] == "nosniff"

    h = file_headers("a.svg", "image/svg+xml")
    assert _disposition_kind(h) == "attachment"
    assert h["Content-Type"] == "image/svg+xml"
    assert "sandbox" in h["Content-Security-Policy"]

    h = file_headers("a.png", "image/png", download=True)
    assert _disposition_kind(h) == "attachment"
    assert h["Content-Type"] == "application/octet-stream"

    h = file_headers("매출 보고서.pdf", "application/pdf")
    assert h["Content-Disposition"] == (
        'inline; filename="__ ___.pdf"; '
        "filename*=UTF-8''%EB%A7%A4%EC%B6%9C%20%EB%B3%B4%EA%B3%A0%EC%84%9C.pdf"
    )

    # 헤더를 깨는 글자는 들어가지 않는다(이름 정리를 거치지 않은 값이 와도)
    h = file_headers('a"b\\c\r\nX: y.png', "image/png")
    assert "\r" not in h["Content-Disposition"] and "\n" not in h["Content-Disposition"]
    assert 'filename="a_b_c__X: y.png"' in h["Content-Disposition"]

    assert file_headers("e.zip", "application/zip", private=True)["Cache-Control"] == "private, no-store"

    h = file_headers("r.html", "text/html", render=True)
    assert _disposition_kind(h) == "inline"
    assert h["Content-Type"] == "text/html; charset=utf-8"
    assert h["Content-Security-Policy"].startswith("sandbox allow-scripts allow-modals allow-popups;")
    assert _disposition_kind(file_headers("r.html", "text/html", render=True, download=True)) == "attachment"
    # 형식 값이 망가져 있으면 내려받기로
    assert file_headers("a", "text/html\r\nX: y")["Content-Type"] == "application/octet-stream"


def test_file_id_from_url():
    assert file_id_from_url(f"/files/{A}/a.png") == A
    assert file_id_from_url(f"http://localhost:5173/files/{A.upper()}/a.png") == A
    assert file_id_from_url(f"/files/{A}") == A
    assert file_id_from_url(f"/files/{A}?download=1") == A
    assert file_id_from_url("/files/not-a-uuid/x") is None
    assert file_id_from_url(f"/files/{A}0/x") is None
    assert file_id_from_url("https://example.com/a.png") is None


def test_file_ids_in():
    block = {
        "properties": {"source": [[f"/files/{A}/a.png"]]},
        "format": {"page_cover": f"http://localhost:5173/files/{B}/b.jpg?x=1"},
    }
    assert file_ids_in(block) == {A, B}
    assert file_ids_in({"x": "/files/not-a-uuid/x"}) == set()
    assert file_ids_in({"x": f"/files/{A.upper()}/a.png"}) == {A}
    assert file_ids_in([f"앞 글자 /files/{A}"]) == {A}
    assert file_ids_in(f"/files/{B}") == {B}
    assert file_ids_in({"title": [["그냥 글"]]}) == set()
    assert file_ids_in(None) == set()


def test_path_of_only_from_uuid(tmp_path):
    root = tmp_path
    assert path_of(root, A) == root / A[:2] / A
    for bad in ("../x", "ab/../../x", "", A.upper(), f"{A}\n", f"../{A}", "not-a-uuid", f"{A}/../../x"):
        with pytest.raises(ValueError):
            path_of(root, bad)


def test_upload_settings_defaults(monkeypatch):
    for key in ("UPLOAD_DIR", "UPLOAD_MAX_BYTES", "UPLOAD_USER_QUOTA_BYTES", "UPLOAD_MIN_FREE_BYTES",
                "LINK_PREVIEW_ENABLED", "LINK_FETCH_ALLOW_LOOPBACK"):
        monkeypatch.delenv(key, raising=False)
    s = Settings(_env_file=None, database_url="x", test_database_url="y")
    assert s.upload_max_bytes == 50 * 1024 * 1024
    assert s.upload_user_quota_bytes == 5 * 1024**3
    assert s.upload_min_free_bytes == 1024**3
    assert s.link_preview_enabled is True
    assert s.link_fetch_allow_loopback is False
    backend = Path(__file__).resolve().parent.parent
    assert s.upload_root() == (backend / "data" / "files").resolve()
    assert s.upload_root().is_absolute()
    absolute = Path(__file__).resolve().parent / "somewhere"
    assert Settings(_env_file=None, database_url="x", test_database_url="y", upload_dir=str(absolute)).upload_root() == absolute
