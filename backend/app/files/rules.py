"""업로드 파일의 이름·형식·헤더·디스크 경로 규칙(원본 apps/server/src/content/files.ts). 모두 순수 함수다.

파일 주소는 `/files/<id>/<이름>`이고 ID는 소문자 UUID다. 브라우저가 코드 없이 보여 주는 형식(이미지·동영상·오디오·
PDF·글자·글꼴)만 그 자리(inline)에서 보여 주고, 실행될 수 있는 형식(HTML, SVG, XML, 스크립트, 모르는 형식)은
샌드박스를 건 내려받기(attachment)로 보낸다. 원본과 달리 화면이 보낸 형식을 그대로 믿지 않고 앞부분 바이트로
확인한다(`decide_mime`).
"""
import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import quote

OCTET = "application/octet-stream"

FILE_ID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
FILE_URL_RE = re.compile(
    r"/files/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(?=/|$|[\"'?#\s])", re.I
)


def is_file_id(value: Any) -> bool:
    """소문자 UUID인지(뒤에 줄바꿈이 붙은 값도 거절한다)."""
    return isinstance(value, str) and FILE_ID_RE.fullmatch(value) is not None


def file_id_from_url(url: str) -> str | None:
    """`/files/<id>` 주소에서 파일 ID(소문자)를 꺼낸다. 원본 fileIdFromUrl."""
    m = FILE_URL_RE.search(url) if isinstance(url, str) else None
    return m.group(1).lower() if m else None


def file_ids_in(value: Any) -> set[str]:
    """레코드 값(dict·list·문자열)에 들어 있는 모든 `/files/<id>` 파일 ID(소문자)."""
    if value is None:
        return set()
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    if "/files/" not in text.lower():
        return set()
    return {m.lower() for m in FILE_URL_RE.findall(text)}


_BAD_NAME_CHARS = re.compile(r'[\\/\x00-\x1f\x7f"<>]')
_LEADING_DOTS = re.compile(r"^\.+")


def clean_file_name(name: Any) -> str:
    """저장하고 헤더에 넣어도 안전한 파일 이름: 경로 구분자·제어 문자·따옴표 없음, 200자. 원본 cleanFileName."""
    s = _BAD_NAME_CHARS.sub("_", "" if name is None else str(name))
    s = _LEADING_DOTS.sub("_", s, count=1).strip()[:200]
    return s or "file"


_MIME_RE = re.compile(r"[a-z0-9][a-z0-9!#$&^_.+-]{0,63}/[a-z0-9][a-z0-9!#$&^_.+-]{0,126}")


def clean_mime(mime: Any) -> str:
    """`type/subtype`(소문자, 매개변수 없음), 아니면 octet-stream. 원본 cleanMime."""
    m = ("" if mime is None else str(mime)).split(";", 1)[0].strip().lower()
    return m if _MIME_RE.fullmatch(m) else OCTET


# 원본 MIME 표 + 동영상·오디오·이미지 몇 가지.
MIME_BY_EXT: dict[str, str] = {
    "md": "text/markdown; charset=utf-8", "markdown": "text/markdown; charset=utf-8",
    "txt": "text/plain; charset=utf-8", "csv": "text/csv; charset=utf-8",
    "html": "text/html; charset=utf-8", "htm": "text/html; charset=utf-8",
    "zip": "application/zip", "json": "application/json",
    "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp",
    "svg": "image/svg+xml", "pdf": "application/pdf",
    "mp4": "video/mp4", "mov": "video/quicktime", "webm": "video/webm",
    "mp3": "audio/mpeg", "wav": "audio/wav", "ogg": "audio/ogg", "m4a": "audio/mp4",
    "avif": "image/avif", "bmp": "image/bmp", "ico": "image/x-icon",
}

_EXT_RE = re.compile(r"\.([a-z0-9]+)$", re.I)


def mime_for(name: str) -> str:
    """확장자로 정한 형식(모르면 octet-stream). 원본 mimeFor."""
    m = _EXT_RE.search(name or "")
    return MIME_BY_EXT.get(m.group(1).lower(), OCTET) if m else OCTET


# ftyp 상자의 주 브랜드(바이트 8~12)로 나누는 형식.
_FTYP_IMAGE = {b"avif": "image/avif", b"avis": "image/avif", b"heic": "image/heic", b"heix": "image/heic",
               b"hevc": "image/heic", b"hevx": "image/heic", b"heim": "image/heic", b"heis": "image/heic",
               b"mif1": "image/heif", b"msf1": "image/heif"}
_FTYP_AUDIO = {b"M4A ", b"M4B ", b"M4P "}


def sniff(head: bytes) -> str | None:
    """앞부분 바이트(첫 64바이트면 충분)의 매직 넘버로 알아낸 수동 형식. 모르면 None."""
    h = bytes(head[:64])
    if h.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if h.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if h.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if h.startswith(b"RIFF") and h[8:12] == b"WEBP":
        return "image/webp"
    if h.startswith(b"RIFF") and h[8:12] == b"WAVE":
        return "audio/wav"
    if len(h) >= 12 and h[4:8] == b"ftyp":
        brand = h[8:12]
        if brand in _FTYP_IMAGE:
            return _FTYP_IMAGE[brand]
        if brand in _FTYP_AUDIO:
            return "audio/mp4"
        if brand == b"qt  ":
            return "video/quicktime"
        return "video/mp4"
    if h.startswith(b"BM") and len(h) >= 14:
        return "image/bmp"
    if h.startswith(b"\x00\x00\x01\x00"):
        return "image/x-icon"
    if h.startswith(b"%PDF-"):
        return "application/pdf"
    if h.startswith(b"\x1a\x45\xdf\xa3"):
        return "video/webm" if b"webm" in h else "video/x-matroska"
    if h.startswith(b"OggS"):
        return "audio/ogg"
    if h.startswith(b"fLaC"):
        return "audio/flac"
    if h.startswith(b"ID3") or _mpeg_audio_frame(h):
        return "audio/mpeg"
    if len(h) >= 3 and h[0] == 0xFF and (h[1] & 0xF6) == 0xF0 and ((h[2] >> 2) & 0x0F) < 13:
        return "audio/aac"  # ADTS 머리(동기 12비트, 레이어 00, 표본 빈도 색인 0~12)
    return None


def _mpeg_audio_frame(h: bytes) -> bool:
    """MPEG 오디오(MP3·MP2) 프레임 머리인지. 동기 11비트만 보면 `FF FE`(UTF-16LE BOM)·`FF FF`도 걸려서
    버전(01 예약 아님), 레이어(II·III만 — `FF FE`·`FF FF`는 레이어 I 자리), 비트레이트 색인(1111 아님),
    표본 빈도 색인(11 아님)까지 본다."""
    if len(h) < 3 or h[0] != 0xFF or (h[1] & 0xE0) != 0xE0:
        return False
    version = (h[1] >> 3) & 0x03
    layer = (h[1] >> 1) & 0x03
    bitrate = h[2] >> 4
    sample_rate = (h[2] >> 2) & 0x03
    return version != 0x01 and layer in (0x01, 0x02) and bitrate != 0x0F and sample_rate != 0x03


SNIFFED_PREFIXES = ("image/", "video/", "audio/", "application/pdf")

# 같은 매직 넘버로 쓰이는 형식 묶음. 화면이 묶음 안의 다른 이름을 적었으면 그 값을 그대로 둔다
# (예: MP4 컨테이너에 담긴 video/quicktime·audio/mp4, WebM에 담긴 audio/webm).
_SAME_CONTAINER: tuple[frozenset[str], ...] = (
    frozenset({"video/mp4", "video/quicktime", "video/x-m4v", "video/3gpp", "audio/mp4", "audio/x-m4a",
               "audio/m4a", "audio/aac", "audio/3gpp"}),
    frozenset({"video/webm", "audio/webm", "video/x-matroska", "audio/x-matroska"}),
    frozenset({"audio/ogg", "video/ogg", "audio/opus", "audio/vorbis"}),
    frozenset({"audio/mpeg", "audio/aac"}),
    frozenset({"audio/wav", "audio/x-wav", "audio/wave", "audio/vnd.wave"}),
    frozenset({"image/x-icon", "image/vnd.microsoft.icon"}),
    frozenset({"image/heic", "image/heif", "image/heic-sequence", "image/heif-sequence"}),
)


def _same_container(a: str, b: str) -> bool:
    return a == b or any(a in group and b in group for group in _SAME_CONTAINER)


def decide_mime(claimed: str | None, name: str, head: bytes) -> str:
    """저장할 형식. 화면이 보낸 형식(없으면 확장자)을 정리하고, 그 자리에서 보이는 형식은 바이트로 확인한다.

    이미지·동영상·오디오·PDF라고 하면서 바이트가 맞지 않으면 알아낸 형식으로 바꾸고, 알아내지 못하면
    octet-stream(항상 내려받기)으로 둔다. SVG와 그 밖의 형식(글자, HTML 등)은 바꾸지 않는다(헤더가 막는다).
    """
    mime = clean_mime(claimed)
    if mime == OCTET:
        mime = clean_mime(mime_for(name))
    if mime == "image/svg+xml" or not mime.startswith(SNIFFED_PREFIXES):
        return mime
    found = sniff(head)
    if found is None:
        return OCTET
    return mime if _same_container(mime, found) else found


# 브라우저가 코드를 돌리지 않고 보여 주는 형식: inline. 나머지는 attachment. 원본 INLINE.
INLINE_RE = re.compile(
    r"^(image/(png|jpeg|gif|webp|avif|bmp|x-icon|vnd\.microsoft\.icon)|video/[\w.+-]+|audio/[\w.+-]+"
    r"|application/pdf|text/plain|text/csv|text/markdown|font/[\w.+-]+)$",
    re.ASCII,
)

_INLINE_CSP = "sandbox; default-src 'none'; img-src 'self' data:; media-src 'self'; style-src 'unsafe-inline'"
_ATTACHMENT_CSP = "sandbox; default-src 'none'; style-src 'unsafe-inline'"
_RENDER_CSP = (
    "sandbox allow-scripts allow-modals allow-popups; default-src 'none'; img-src * data: blob:; "
    "style-src 'unsafe-inline'; script-src 'unsafe-inline'; font-src * data:"
)
_NON_ASCII = re.compile(r"[^\x20-\x7e]")


def file_headers(
    name: str, mime: str, *, download: bool = False, private: bool = False, render: bool = False
) -> dict[str, str]:
    """저장된 파일을 내보낼 때의 응답 헤더. 원본 fileHeaders.

    캐시는 원본(1년 immutable)과 달리 1시간으로 줄인다(권한을 잃은 사람의 브라우저 캐시가 오래 남지 않게).
    """
    mime = clean_mime(mime)
    ascii_name = _NON_ASCII.sub("_", name).replace('"', "_").replace("\\", "_")
    encoded = quote(name, safe="")

    def disposition(kind: str) -> str:
        return f"{kind}; filename=\"{ascii_name}\"; filename*=UTF-8''{encoded}"

    base = {
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store" if private else "private, max-age=3600",
    }
    if render and mime == "text/html" and not download:
        # 서버가 만든 내보내기(PDF 인쇄 보기): 그 자리에서 보이지만 출처 없는 샌드박스 안(쿠키·앱 접근 없음)
        return {
            **base,
            "Content-Type": "text/html; charset=utf-8",
            "Content-Disposition": disposition("inline"),
            "Content-Security-Policy": _RENDER_CSP,
        }
    if not download and INLINE_RE.fullmatch(mime):
        headers = {
            **base,
            "Content-Type": f"{mime}; charset=utf-8" if mime.startswith("text/") else mime,
            "Content-Disposition": disposition("inline"),
        }
        if mime != "application/pdf":
            headers["Content-Security-Policy"] = _INLINE_CSP
        return headers
    # SVG는 <img>로 그릴 수 있게 형식을 남기고, 문서로 열면 샌드박스를 건 내려받기다
    return {
        **base,
        "Content-Type": "image/svg+xml" if mime == "image/svg+xml" else OCTET,
        "Content-Disposition": disposition("attachment"),
        "Content-Security-Policy": _ATTACHMENT_CSP,
    }


def path_of(root: Path, file_id: str) -> Path:
    """파일 바이트가 있는 디스크 경로 `<root>/<id 앞 2글자>/<id>`. ID에서만 만든다(이름·DB 값은 쓰지 않음)."""
    if not is_file_id(file_id):
        raise ValueError("올바른 파일 ID가 아닙니다.")
    path = root / file_id[:2] / file_id
    base = root.resolve()
    if not path.resolve().is_relative_to(base):
        raise ValueError("업로드 디렉터리 밖의 경로입니다.")
    return path
