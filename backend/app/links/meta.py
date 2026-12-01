"""가져온 HTML에서 미리보기 정보를 읽는다(원본 api/modules/blocks.ts parseMeta·videoEmbed·iframeSrc).

HTML 파서 패키지를 넣지 않고 정규식으로 `<meta>`·`<link>`·`<title>`만 본다(원본과 같음). 결과 주소는 모두 절대 주소이고
http(s)가 아닌 이미지·아이콘·oEmbed 주소는 버린다(화면이 `<img src>`·`<iframe src>`로 쓰므로 `javascript:` 등을 막는다).
"""
import codecs
import html as html_lib
import re
import urllib.parse
from dataclasses import dataclass

MAX_HTML_CHARS = 300_000
MAX_TITLE = 500
MAX_DESCRIPTION = 1000
MAX_URL_LENGTH = 4096
# oEmbed `html`은 이만큼만 본다(iframe 하나에 충분하다)
MAX_OEMBED_HTML_CHARS = 16 * 1024

# 정규식은 모두 선형 시간이어야 한다(가져온 HTML은 공격자가 정한다, ReDoS). 태그는 다음 `<`에서 멈추고(`[^<>]*`),
# 따옴표 값은 닫는 따옴표가 없으면 끝까지 먹고 끝낸다(실패해서 다시 훑지 않게). `.*?`로 닫는 태그를 찾지 않는다.
_META_RE = re.compile(r"<meta\b[^<>]*>", re.I)
_LINK_RE = re.compile(r"<link\b[^<>]*>", re.I)
_IFRAME_RE = re.compile(r"<iframe\b[^<>]*>", re.I)
_TITLE_OPEN_RE = re.compile(r"<title\b[^<>]*>", re.I)
_TITLE_CLOSE_RE = re.compile(r"</title", re.I)
_TAG_RE = re.compile(r"<[^<>]*>")
_ATTR_RE = re.compile(r"""([^\s=/>"']+)(?:\s*=\s*(?:"([^"]*)"?|'([^']*)'?|([^\s"'>]+)))?""")
_CHARSET_RE = re.compile(r"""charset\s*=\s*["']?\s*([A-Za-z0-9_.:-]+)""", re.I)
_BAD_URL_CHARS_RE = re.compile(r"[\x00-\x20\x7f]")
_YOUTUBE_ID_RE = re.compile(r"[A-Za-z0-9_-]+")
_LOOM_ID_RE = re.compile(r"[A-Za-z0-9]+")

# 브라우저처럼: EUC-KR은 그 확장인 CP949로, Latin-1·ASCII는 Windows-1252로 읽는다
_CODEC_ALIASES = {"euc_kr": "cp949", "iso8859-1": "cp1252", "ascii": "cp1252"}

_TITLE_KEYS = ("og:title", "twitter:title")
_DESCRIPTION_KEYS = ("og:description", "twitter:description", "description")
_IMAGE_KEYS = ("og:image", "og:image:url", "og:image:secure_url", "twitter:image", "twitter:image:src")


@dataclass
class PageMeta:
    title: str | None = None
    description: str | None = None
    icon: str | None = None
    image: str | None = None
    oembed: str | None = None


def is_http_url(s: object) -> bool:
    """`http://`·`https://`로 시작하고 호스트가 있는 주소인지(공백·제어 문자 없음, 4,096자 이하)."""
    if not isinstance(s, str) or not s or len(s) > MAX_URL_LENGTH or _BAD_URL_CHARS_RE.search(s):
        return False
    try:
        parts = urllib.parse.urlsplit(s)
        return parts.scheme.lower() in ("http", "https") and bool(parts.hostname)
    except ValueError:
        return False


def _attrs(tag: str) -> dict[str, str]:
    inner = re.sub(r"^<\w+", "", tag).rstrip(">").rstrip("/")
    out: dict[str, str] = {}
    for m in _ATTR_RE.finditer(inner):
        name = m.group(1).lower()
        if name not in out:
            value = next((g for g in m.group(2, 3, 4) if g is not None), "")
            out[name] = html_lib.unescape(value)
    return out


def _clean(s: str | None, limit: int) -> str | None:
    if not s:
        return None
    t = " ".join(s.split())
    return t[:limit] or None


def _absolute(base_url: str, ref: str | None) -> str | None:
    if not ref or not ref.strip():
        return None
    try:
        url = urllib.parse.urljoin(base_url, ref.strip())
    except ValueError:
        return None
    return url if is_http_url(url) else None


def _title_text(head: str) -> str | None:
    """첫 `<title…>`부터 그 뒤 첫 `</title`까지의 글(안의 태그는 지우고 엔터티는 한 번 푼다). 닫는 태그가 없으면 None."""
    m = _TITLE_OPEN_RE.search(head)
    if not m:
        return None
    end = _TITLE_CLOSE_RE.search(head, m.end())
    if not end:
        return None
    # <meta> 값은 _attrs에서 이미 엔터티를 풀었다. <title> 글은 여기서 한 번만 푼다
    return html_lib.unescape(_TAG_RE.sub("", head[m.end():end.start()]))


def parse_meta(html: str, base_url: str) -> PageMeta:
    """앞 300,000자에서 제목(og → twitter → `<title>`)·설명·대표 이미지·아이콘(없으면 `/favicon.ico`)·oEmbed 주소를 읽는다."""
    head = html[:MAX_HTML_CHARS]
    metas: dict[str, str] = {}
    for tag in _META_RE.findall(head):
        a = _attrs(tag)
        key = (a.get("property") or a.get("name") or "").strip().lower()
        if key and "content" in a and key not in metas:
            metas[key] = a["content"]

    def first(keys: tuple[str, ...]) -> str | None:
        return next((metas[k] for k in keys if metas.get(k, "").strip()), None)

    title = _clean(first(_TITLE_KEYS), MAX_TITLE)
    if title is None:
        title = _clean(_title_text(head), MAX_TITLE)
    description = _clean(first(_DESCRIPTION_KEYS), MAX_DESCRIPTION)
    image = next((u for k in _IMAGE_KEYS if (u := _absolute(base_url, metas.get(k)))), None)

    icons: list[str] = []
    touch_icons: list[str] = []
    oembed = None
    for tag in _LINK_RE.findall(head):
        a = _attrs(tag)
        rel = a.get("rel", "").lower().split()
        href = a.get("href")
        if "icon" in rel:
            icons.append(href or "")
        elif "apple-touch-icon" in rel or "apple-touch-icon-precomposed" in rel:
            touch_icons.append(href or "")
        if oembed is None and a.get("type", "").strip().lower() in ("application/json+oembed", "text/json+oembed"):
            oembed = _absolute(base_url, href)
    icon = next((u for h in icons + touch_icons if (u := _absolute(base_url, h))), None)
    if icon is None:
        icon = _absolute(base_url, "/favicon.ico")
    return PageMeta(title=title, description=description, icon=icon, image=image, oembed=oembed)


def _codec(name: str | None) -> str | None:
    if not name:
        return None
    try:
        info = codecs.lookup(name.strip())
    except LookupError:
        return None
    if not getattr(info, "_is_text_encoding", True):
        return None
    return _CODEC_ALIASES.get(info.name, info.name)


def decode_body(body: bytes, content_type: str) -> str:
    """응답 바이트를 글자로: 헤더의 문자셋 → 앞부분 `<meta charset>`·`http-equiv`의 문자셋 → UTF-8. 깨진 바이트는 바꾼다."""
    m = _CHARSET_RE.search(content_type or "")
    codec = _codec(m.group(1)) if m else None
    if codec is None:
        sniff = body[:4096].decode("ascii", "replace")
        for tag in _META_RE.findall(sniff):
            if (m := _CHARSET_RE.search(tag)) and (codec := _codec(m.group(1))):
                break
    try:
        return body.decode(codec or "utf-8", "replace")
    except LookupError:
        return body.decode("utf-8", "replace")


def video_embed(url: object) -> str | None:
    """YouTube·Vimeo·Loom 주소를 그 서비스의 임베드 플레이어 주소로. 그 밖은 None."""
    if not is_http_url(url):
        return None
    parts = urllib.parse.urlsplit(url)  # type: ignore[arg-type]
    host = (parts.hostname or "").lower().removeprefix("www.")
    segs = [s for s in parts.path.split("/") if s]
    if host in ("youtu.be", "youtube.com", "m.youtube.com", "music.youtube.com", "youtube-nocookie.com"):
        vid = None
        if host == "youtu.be":
            vid = segs[0] if segs else None
        elif segs[:1] == ["watch"]:
            vid = (urllib.parse.parse_qs(parts.query).get("v") or [None])[0]
        elif len(segs) >= 2 and segs[0] in ("shorts", "embed", "live", "v"):
            vid = segs[1]
        return f"https://www.youtube.com/embed/{vid}" if vid and _YOUTUBE_ID_RE.fullmatch(vid) else None
    if host in ("vimeo.com", "player.vimeo.com"):
        num = next((s for s in segs if s.isascii() and s.isdigit()), None)
        return f"https://player.vimeo.com/video/{num}" if num else None
    if host == "loom.com" and len(segs) >= 2 and segs[0] in ("share", "embed") and _LOOM_ID_RE.fullmatch(segs[1]):
        return f"https://www.loom.com/embed/{segs[1]}"
    return None


def iframe_src(html: object) -> str | None:
    """oEmbed `html`(앞 16KB)의 첫 `<iframe>` `src`(http(s)만). 없거나 다른 형식이면 None."""
    if not isinstance(html, str):
        return None
    m = _IFRAME_RE.search(html[:MAX_OEMBED_HTML_CHARS])
    if not m:
        return None
    src = (_attrs(m.group(0)).get("src") or "").strip()
    return src if is_http_url(src) else None
