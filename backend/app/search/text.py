"""검색 글자와 검색어 규칙: 원본 apps/server/src/search.ts의 순수 함수 부분.

DB를 열지 않고 입력을 바꾸지 않는다. 색인 줄은 블록 레코드 하나만 보고 정하고, 그 블록의 페이지·속성 종류·권한은
조회할 때 따진다(app.search.query).
"""
import re
from collections.abc import Callable
from typing import Any

from app.records.richtext import annotations_of

PAGE_TYPES = frozenset({"page", "collection_view_page"})
# 빠른 찾기가 값을 찾지 않는 데이터베이스 속성 종류(선택 값은 데이터베이스 검색으로 찾는다)
UNSEARCHED_TYPES = frozenset(
    {"select", "multi_select", "status", "person", "relation", "checkbox", "file", "created_by", "last_edited_by", "button"}
)
MAX_TERMS = 12

# (그룹 ID, 공간 ID) → "@이름", 모르면 ""
GroupName = Callable[[str, str | None], str]

# 영어 월 이름은 예전 검색어("October 1")도 계속 찾도록 남긴다. 화면에 보이는 한국어 형식이 먼저다.
_MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TERM_RE = re.compile(r"[\"“”]([^\"“”]*)[\"“”]?|([^\s\"“”]+)")
_SPACES = re.compile(r"\s+")


def searchable_text(rt: Any, space_id: str | None = None, group_name: GroupName | None = None) -> str:
    """원본 searchableText. 날짜 멘션은 한국어·ISO·영어 형식으로, 그룹 멘션은 `@이름`으로, 사람·페이지 멘션은 빼고 읽는다.

    한국어는 화면에 보이는 형식들을 모두 넣는다: "2026년 10월 1일", "10월 1일", "2026년 10월 01일", "2026.10.01."
    """
    if not isinstance(rt, list):
        return ""
    out = []
    for d in rt:
        if not isinstance(d, list) or not d:
            continue
        raw = annotations_of(d)
        anns = [a for a in raw if isinstance(a, list) and a] if isinstance(raw, list) else []
        date = next((a[1] for a in anns if a[0] == "d" and len(a) > 1), None)
        start = date.get("start_date") if isinstance(date, dict) else None
        if isinstance(start, str) and _DATE_RE.match(start):
            y, m, dd = (int(x) for x in start.split("-"))
            if 1 <= m <= 12:
                name = _MONTHS[m - 1]
                out.append(
                    f" {y}년 {m}월 {dd}일 {m}월 {dd}일 {y}년 {m}월 {dd:02d}일 {y}.{m:02d}.{dd:02d}. {start}"
                    f" {name} {dd}, {y} {name[:3]} {dd} "
                )
                continue
        group = next((a for a in anns if a[0] == "g"), None)
        if group is not None:
            gid = group[1] if len(group) > 1 else None
            sid = group[2] if len(group) > 2 and isinstance(group[2], str) else space_id
            out.append(f" {group_name(gid, sid) if group_name and isinstance(gid, str) else ''} ")
            continue
        if isinstance(d[0], str):
            out.append(d[0])
    return "".join(out).replace("‣", " ").replace("⁍", " ")


def clean(s: str) -> str:
    """공백 묶음을 한 칸으로, 앞뒤 공백 제거."""
    return _SPACES.sub(" ", s).strip()


def is_page_like(b: dict) -> bool:
    """페이지 종류이거나 데이터베이스 행."""
    return b.get("type") in PAGE_TYPES or b.get("parent_table") == "collection"


def index_rows(block: dict, group_name: GroupName | None = None) -> list[tuple[str, str]]:
    """원본 writeIndex를 블록 하나만 보고 정하게 바꾼 것: (kind, 글자) 줄들.

    행 속성은 종류·스키마를 보지 않고 `prop:<속성 ID>`로 모두 쓴다(조회 때 거른다)."""
    if block.get("alive") is not True:
        return []
    space_id = block.get("space_id")
    props = block.get("properties") if isinstance(block.get("properties"), dict) else {}
    rows: list[tuple[str, str]] = []
    title = clean(searchable_text(props.get("title"), space_id, group_name))
    if title:
        rows.append(("page" if is_page_like(block) else "block", title))
    if block.get("parent_table") == "collection":
        for key, value in props.items():
            if key == "title":
                continue
            text = clean(searchable_text(value, space_id, group_name))
            if text:
                rows.append((f"prop:{key}", text))
    return rows


def search_terms(query: str) -> list[str]:
    """원본 searchTerms: 따옴표 안은 한 덩어리, 대소문자 무시 중복 제거, 앞 12개."""
    out: list[str] = []
    seen: set[str] = set()
    for m in _TERM_RE.finditer(query or ""):
        term = clean(m.group(1) if m.group(1) is not None else (m.group(2) or ""))
        if term and term.lower() not in seen:
            seen.add(term.lower())
            out.append(term)
    return out[:MAX_TERMS]


def like_pattern(term: str) -> str:
    """ILIKE 부분 일치 패턴(SQL은 ESCAPE '\\'). `\\`·`%`·`_`는 글자 그대로."""
    return "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
