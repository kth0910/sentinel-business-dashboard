"""가져오기 해석기들이 함께 쓰는 문맥·상한·링크 규칙."""
import re
from collections.abc import Callable
from dataclasses import dataclass, field

MAX_BLOCKS = 20_000  # 가져오기 한 번에 만들 블록(원본 MAX_BLOCKS)
MAX_DEPTH = 20  # 목록·인용·HTML 중첩: 넘으면 더 깊이 들어가지 않고 글자로 둔다
MAX_INLINE = 20_000  # 이보다 긴 글자는 인라인 서식을 해석하지 않는다
MAX_LINE = 20_000  # 이보다 긴 줄은 블록 문법을 보지 않고 문단으로

TOO_LARGE = "가져올 내용이 너무 큽니다."

_SCHEME = re.compile(r"^([a-zA-Z][a-zA-Z0-9+.\-]*):")
_LINK_SCHEMES = {"http", "https", "mailto", "tel"}
_INVISIBLE = re.compile(r"[\x00-\x20\x7f]")


class ImportTooLarge(Exception):
    """블록 상한을 넘었다."""


def safe_href(raw: str | None) -> str | None:
    """원본 safeHref: http(s)·mailto·tel 또는 상대 주소. 그 밖의 스킴(javascript: 등)은 None."""
    if not isinstance(raw, str):
        return None
    s = raw.strip()
    if not s:
        return None
    m = _SCHEME.match(_INVISIBLE.sub("", s))
    if m and m.group(1).lower() not in _LINK_SCHEMES:
        return None
    return s


def external_href(raw: str | None) -> str | None:
    """가져온 문서에 남길 링크: 절대 http(s)·mailto·tel만(앱 안의 상대 주소는 뜻이 달라져 버린다)."""
    s = safe_href(raw)
    if s and _SCHEME.match(s):
        return s
    return None


@dataclass
class ParseCtx:
    """해석 문맥. resolve_*는 ZIP 가져오기가 채운다(없으면 외부 주소만 남긴다)."""

    resolve_image: Callable[[str], str | None] | None = None
    resolve_link: Callable[[str], str | None] | None = None
    resolve_page_link: Callable[[str], dict | None] | None = None
    budget: list[int] = field(default_factory=lambda: [MAX_BLOCKS])

    def spend(self, n: int = 1) -> None:
        self.budget[0] -= n
        if self.budget[0] < 0:
            raise ImportTooLarge

    def link(self, href: str) -> str | None:
        if self.resolve_link:
            r = self.resolve_link(href)
            if r:
                return r
        return external_href(href)

    def image(self, src: str) -> str | None:
        if self.resolve_image:
            r = self.resolve_image(src)
            if r:
                return r
        s = external_href(src)
        return s if s and s.lower().startswith(("http://", "https://")) else None
