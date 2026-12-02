"""표 파일(CSV·TSV) 해석·쓰기와 열 형식 추정: 원본 content/csv.ts.

해석은 데이터베이스 CSV 가져오기와 같은 `databases.rows.parse_csv`(따옴표·CRLF, 행·열 상한)를 쓰고, 여기서는
BOM과 구분자(첫 줄에서 `,`·`;`·탭 중 가장 많은 것)만 정한다. 결과 데이터베이스 명세는 `spec.OpsBuilder`가 쓴다.
"""
import re
from typing import Any

from app.databases.rows import CsvTooLarge, parse_csv
from app.transfer.spec import short_prop_id

MAX_LINES = 10_001  # 머리글 포함
MAX_COLUMNS = 200
TOO_LARGE = "CSV가 너무 큽니다. 최대 10,000행, 200열까지 가져올 수 있습니다."

CSV_COLUMN_TYPES = ["text", "number", "select", "multi_select", "status", "date", "checkbox", "url", "email", "phone_number"]

_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
_ISO = re.compile(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:[ T].*)?$")
_US = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})(?:\s.*)?$")
_NAMED = re.compile(r"^([A-Za-z]{3,9})\.?\s+(\d{1,2}),?\s+(\d{4})(?:\s.*)?$")
_KO = re.compile(r"^(\d{4})년\s*(\d{1,2})월\s*(\d{1,2})일(?:\s.*)?$")
# 화면이 체크박스를 "체크됨"/"체크 해제됨"으로 보여 주므로 한국어 표기도 체크박스로 읽는다.
_CHECK = re.compile(r"^(yes|no|true|false|checked|unchecked|x|✓|✅|☐|예|아니요|아니오|체크됨|체크 해제됨)$", re.IGNORECASE)
_CHECKED = re.compile(r"^(yes|true|checked|x|✓|✅|1|예|체크됨)$", re.IGNORECASE)
_NUMBER = re.compile(r"^[-+]?[$€£₩¥]?\s?\d{1,3}(?:,\d{3})*(?:\.\d+)?%?$|^[-+]?\d+(?:\.\d+)?%?$")
_URL = re.compile(r"^https?://\S+$", re.IGNORECASE)
MAX_TYPED_CELL = 1000  # 이보다 긴 값이 있는 열은 글자로 본다(형식 검사 정규식이 긴 값에서 느려지지 않게)
_MULTI_NAME = re.compile(r"tag|label|categor|skill|topic|태그|분류|라벨", re.IGNORECASE)
_NUMBER_STRIP = re.compile(r"[$€£₩¥,%\s]")


class TableTooLarge(Exception):
    """행·열 상한을 넘었다."""


def _sniff(text: str) -> str:
    first = text.split("\n", 1)[0]
    counts = [(first.count(d), d) for d in (",", ";", "\t")]
    best = max(counts, key=lambda x: x[0])
    return best[1] if best[0] > 0 else ","


def parse_table(text: str, kind: str = "csv") -> list[list[str]]:
    """CSV(구분자 추정) 또는 TSV 글자 → 행 목록(모두 빈 줄 제외). 상한을 넘으면 TableTooLarge."""
    if text.startswith("﻿"):
        text = text[1:]
    delim = "\t" if kind == "tsv" else _sniff(text)
    try:
        return parse_csv(text, MAX_LINES, MAX_COLUMNS, delim)
    except CsvTooLarge:
        raise TableTooLarge from None


_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def _defuse_formula(v: str) -> str:
    """엑셀·구글 시트가 수식으로 실행하는 셀(CSV 수식 주입)은 앞에 '를 붙인다. 음수 같은 숫자는 그대로."""
    if not v.startswith(_FORMULA_START):
        return v
    try:
        float(v)
        return v
    except ValueError:
        return "'" + v


def csv_escape(v: str) -> str:
    v = _defuse_formula(v)
    return f'"{v.replace(chr(34), chr(34) * 2)}"' if any(c in v for c in '",\n\r') else v


def to_csv(rows: list[list[str]]) -> str:
    """BOM과 CRLF가 붙은 CSV(엑셀이 한글을 바로 읽는다)."""
    return "﻿" + "\r\n".join(",".join(csv_escape(c or "") for c in r) for r in rows) + "\r\n"


def parse_date_cell(v: str) -> str | None:
    """흔한 날짜 표기 → YYYY-MM-DD(모르면 None)."""
    s = v.strip()
    for rx, order in ((_ISO, (1, 2, 3)), (_KO, (1, 2, 3)), (_US, (3, 1, 2))):
        m = rx.match(s)
        if m:
            y, mo, d = (m.group(i) for i in order)
            if 1 <= int(mo) <= 12 and 1 <= int(d) <= 31:
                return f"{y}-{int(mo):02d}-{int(d):02d}"
            return None
    m = _NAMED.match(s)
    if m and m.group(1)[:3].lower() in _MONTHS:
        mi = _MONTHS.index(m.group(1)[:3].lower()) + 1
        if 1 <= int(m.group(2)) <= 31:
            return f"{m.group(3)}-{mi:02d}-{int(m.group(2)):02d}"
    return None


def _is_email(v: str) -> bool:
    """`이름@도메인.끝`(공백 없음, `@` 하나, 도메인에 점). 정규식 대신 나눠 본다."""
    if any(c.isspace() for c in v) or v.count("@") != 1:
        return False
    local, domain = v.split("@")
    if not local:
        return False
    head, dot, tail = domain.rpartition(".")
    return bool(dot and head and tail)


def infer_column_type(name: str, values: list[str]) -> str:
    """원본 inferType: 열 이름과 값으로 고른 속성 형식."""
    vals = [v.strip() for v in values if v and v.strip()]
    if not vals or any(len(v) > MAX_TYPED_CELL for v in vals):
        return "text"
    if all(_CHECK.match(v) for v in vals):
        return "checkbox"
    if all(_NUMBER.match(v) for v in vals):
        return "number"
    if all(parse_date_cell(v) for v in vals):
        return "date"
    if all(_URL.match(v) for v in vals):
        return "url"
    if all(_is_email(v) for v in vals):
        return "email"
    multi = any("," in v for v in vals) and all(
        all(0 < len(p.strip()) <= 30 for p in v.split(",")) for v in vals
    )
    if multi and _MULTI_NAME.search(name):
        return "multi_select"
    distinct = set(vals)
    if len(vals) >= 2 and len(distinct) <= max(2, min(12, -(-len(vals) // 2))) and all(len(v) <= 40 for v in vals):
        return "select"
    return "text"


def parse_number(raw: str) -> float | None:
    try:
        n = float(_NUMBER_STRIP.sub("", raw))
    except ValueError:
        return None
    return n if n == n and n not in (float("inf"), float("-inf")) else None


def clean_types(raw: Any) -> dict[int, str]:
    """화면이 보낸 열 형식 지정 `{열 번호: 형식 | "skip"}`(원본 csvTypes 검사)."""
    out: dict[int, str] = {}
    if not isinstance(raw, dict):
        return out
    for k, v in raw.items():
        if isinstance(k, str) and k.isdigit() and len(k) <= 3 and (v == "skip" or v in CSV_COLUMN_TYPES):
            out[int(k)] = v
    return out


def header_names(header: list[str]) -> list[str]:
    return [h.strip() or ("이름" if i == 0 else f"열 {i + 1}") for i, h in enumerate(header)]


def rows_to_db(name: str, table: list[list[str]], types: dict[int, str] | None = None) -> dict:
    """행 목록 → 데이터베이스 명세(첫 열은 제목). `types`는 열 번호별 형식 지정(`skip`이면 뺌)."""
    rows = [list(r) for r in table]
    header = header_names(rows.pop(0) if rows else ["이름"])
    types = types or {}
    schema: dict[str, dict] = {}
    ids: list[str] = []
    used: set[str] = {"title"}
    for ci, h in enumerate(header):
        if ci == 0:
            ids.append("title")
            schema["title"] = {"name": h, "type": "title"}
            continue
        override = types.get(ci)
        if override == "skip":
            ids.append("")
            continue
        pid = short_prop_id()
        while pid in used:
            pid = short_prop_id()
        used.add(pid)
        ids.append(pid)
        col = [r[ci] if ci < len(r) else "" for r in rows]
        kind = override if override in CSV_COLUMN_TYPES else infer_column_type(h, col)
        spec: dict = {"name": h, "type": kind}
        if kind in ("select", "multi_select", "status"):
            opts: dict[str, None] = {}
            for cell in col:
                for part in (cell.split(",") if kind == "multi_select" else [cell]):
                    if part.strip():
                        opts[part.strip()] = None
            spec["options"] = list(opts)[:200]
        if kind == "number":
            if any(c.strip().lstrip("+-").startswith("$") for c in col):
                spec["number_format"] = "dollar"
            elif any(c.strip().endswith("%") for c in col):
                spec["number_format"] = "percent"
            elif any("₩" in c for c in col):
                spec["number_format"] = "won"
        schema[pid] = spec
    db_rows = []
    for r in rows:
        values: dict[str, Any] = {}
        for ci, pid in enumerate(ids):
            raw = (r[ci] if ci < len(r) else "").strip()
            if not raw or not pid:
                continue
            kind = schema[pid]["type"]
            if kind == "number":
                n = parse_number(raw)
                if n is not None:
                    values[pid] = n / 100 if schema[pid].get("number_format") == "percent" else n
            elif kind == "date":
                d = parse_date_cell(raw)
                if d:
                    values[pid] = {"date": d}
            elif kind == "multi_select":
                values[pid] = [x.strip() for x in raw.split(",") if x.strip()]
            elif kind == "checkbox":
                values[pid] = bool(_CHECKED.match(raw))
            else:
                values[pid] = raw
        db_rows.append({"values": values})
    return {"name": name, "schema": schema, "rows": db_rows, "views": [{"type": "table", "name": "표"}]}
