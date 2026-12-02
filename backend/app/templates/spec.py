"""선언형 블록 명세 → 레코드: 원본 litpage-ref/apps/server/src/content/spec.ts의 OpsBuilder를 옮긴 것(갤러리 부분).

명세(dict)의 키: `type`, `text`(문자열 또는 리치 텍스트), `props`, `format`, `children`, `icon`, `cover`, `checked`,
`language`, `table`(표 행 목록), `table_header`, `url`, `db`(데이터베이스 명세). 데이터베이스 명세: `name`,
`description`, `schema`({속성 ID: {name, type, options, number_format}}), `rows`([{values, icon, children}]),
`views`([{type, name, group_by, visible, sort}]).

원본과 다른 점: 레코드 ID를 만드는 함수를 받는다(갤러리 미리 보기는 템플릿마다 늘 같은 ID를 쓴다). 상태 속성의
기본 선택지·그룹 이름은 한국어. 만든 레코드는 연산 대신 (테이블, 레코드) 목록으로 모은다.
"""
import re
from collections.abc import Callable
from typing import Any

RichText = list[list[Any]]

DEFAULT_TITLE_WIDTH = 280
DEFAULT_COLUMN_WIDTH = 200
COLORS = ("default", "gray", "brown", "orange", "yellow", "green", "blue", "purple", "pink", "red")
VIEW_NAMES = {"table": "표", "board": "보드", "gallery": "갤러리", "list": "리스트", "calendar": "캘린더", "timeline": "타임라인"}
_DONE = re.compile(r"done|complete|finished|launched|shipped|완료|출시|다 읽음", re.I)
_DOING = re.compile(r"progress|doing|reading|active|review|planning|started|진행|읽는 중|검토|계획", re.I)
_NOT_STARTED = re.compile(r"not started|시작 전", re.I)
_PROP_CHARS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"


def rt(v: str | RichText | None) -> RichText:
    if v is None:
        return []
    if isinstance(v, str):
        return [[v]] if v else []
    return v


def encode_row_value(prop: dict, v: Any) -> RichText | None:
    """원본 encodeRowValue: 행 값(문자열·숫자·참거짓·목록·{date, end})을 저장 모양으로."""
    if v is None or v == "":
        return None
    t = prop.get("type")
    if t in ("title", "text", "url", "email", "phone_number"):
        return [[str(v)]]
    if t == "number":
        if isinstance(v, bool):
            v = int(v)
        n = v if isinstance(v, (int, float)) else float(re.sub(r"[^0-9.\-]", "", str(v)) or "nan")
        if n != n:  # NaN
            return None
        return [[_number_text(n)]]
    if t == "checkbox":
        checked = v is True or bool(re.fullmatch(r"yes|true|x|1|checked|✓|✅", str(v), re.I))
        return [["Yes" if checked else "No"]]
    if t in ("select", "status"):
        name = str(v[0]) if isinstance(v, list) and v else str(v)
        return _select([name])
    if t == "multi_select":
        names = [str(x) for x in v] if isinstance(v, list) else [s.strip() for s in str(v).split(",")]
        return _select(names)
    if t == "date":
        if isinstance(v, dict):
            d = {"type": "daterange", "start_date": v["date"], "end_date": v["end"]} if v.get("end") else {"type": "date", "start_date": v["date"]}
        else:
            d = {"type": "date", "start_date": str(v)}
        return [["‣", [["d", d]]]]
    return [[str(v)]]


def _number_text(n: float) -> str:
    """JS String(n)과 같게: 정수면 소수점 없이."""
    if isinstance(n, float) and n.is_integer():
        return str(int(n))
    return str(n)


def _select(names: list[str]) -> RichText | None:
    clean = [n.replace(",", " ").strip() for n in names]
    clean = [n for n in clean if n]
    return [[",".join(clean)]] if clean else None


class SpecBuilder:
    """명세에서 새 레코드(블록·데이터 소스·보기)를 만든다. `records`는 부모가 자식보다 먼저 오지 않을 수 있다
    (원본처럼 자식부터 만든다) — 한 트랜잭션으로 쓰므로 상관없다."""

    def __init__(self, space_id: str, user_id: str, now: int, new_id: Callable[[], str]):
        self.space_id = space_id
        self.user_id = user_id
        self.now = now
        self.new_id = new_id
        self.records: list[tuple[str, dict]] = []
        self.block_count = 0

    def _meta(self) -> dict:
        return {
            "space_id": self.space_id, "alive": True,
            "created_time": self.now, "created_by_id": self.user_id, "created_by_table": "lit_user",
            "last_edited_time": self.now, "last_edited_by_id": self.user_id, "last_edited_by_table": "lit_user",
        }

    def _short_prop_id(self) -> str:
        raw = self.new_id().replace("-", "")
        n = int(raw[:12], 16)
        out = ""
        for _ in range(4):
            out += _PROP_CHARS[n % len(_PROP_CHARS)]
            n //= len(_PROP_CHARS)
        return out

    def block(self, spec: dict, parent_id: str, parent_table: str, extra: dict | None = None) -> str:
        """블록(과 하위 트리)을 만들고 새 ID를 돌려준다."""
        extra = extra or {}
        bid = extra.get("id") or self.new_id()
        self.block_count += 1
        t = spec["type"]
        properties: dict = dict(spec.get("props") or {})
        fmt: dict = dict(spec.get("format") or {})
        if "text" in spec and t not in ("collection_view", "collection_view_page"):
            properties["title"] = rt(spec["text"])
        if t == "to_do":
            properties["checked"] = [["Yes" if spec.get("checked") else "No"]]
        if t == "code":
            properties["language"] = [[spec.get("language") or "Plain Text"]]
        if spec.get("icon"):
            fmt["page_icon"] = spec["icon"]
        if spec.get("cover"):
            fmt["page_cover"] = spec["cover"]
            fmt["page_cover_position"] = 0.5
        value: dict = {"type": t, "properties": properties, "format": fmt, "parent_id": parent_id,
                       "parent_table": parent_table, **self._meta(), **extra, "id": bid}
        content: list[str] = []
        if t == "table" and spec.get("table"):
            table = spec["table"]
            cols = [self._short_prop_id() for _ in range(max(1, *(len(r) for r in table)))]
            fmt["table_block_column_order"] = cols
            fmt["table_block_column_header"] = spec.get("table_header") is not False
            fmt["table_block_row_header"] = False
            for row in table:
                rid = self.new_id()
                props = {c: rt(row[i]) for i, c in enumerate(cols) if i < len(row)}
                self.records.append(("block", {"id": rid, "type": "table_row", "properties": props, "format": {},
                                               "parent_id": bid, "parent_table": "block", **self._meta()}))
                content.append(rid)
        elif t in ("collection_view", "collection_view_page") and spec.get("db"):
            cid, view_ids = self.database(spec["db"], bid)
            value["collection_id"] = cid
            value["view_ids"] = view_ids
            fmt["collection_pointer"] = {"id": cid, "table": "collection", "spaceId": self.space_id}
            properties.pop("title", None)
        else:
            content = [self.block(c, bid, "block") for c in spec.get("children") or []]
        if content:
            value["content"] = content
        if not fmt:
            value.pop("format")
        if not properties:
            value.pop("properties")
        self.records.append(("block", value))
        return bid

    def database(self, db: dict, block_id: str) -> tuple[str, list[str]]:
        """데이터베이스 블록의 데이터 소스·보기·행을 만들고 (데이터 소스 ID, 보기 ID 목록)을 돌려준다."""
        cid = self.new_id()
        schema = {pid: self._property(p) for pid, p in db["schema"].items()}
        row_ids: list[str] = []
        for row in db.get("rows") or []:
            rid = self.new_id()
            row_ids.append(rid)
            props = {}
            for pid, v in (row.get("values") or {}).items():
                if pid in schema:
                    enc = encode_row_value(schema[pid], v)
                    if enc:
                        props[pid] = enc
            content = [self.block(c, rid, "block") for c in row.get("children") or []]
            self.block_count += 1
            rec = {"id": rid, "type": "page", "properties": props, "parent_id": cid, "parent_table": "collection", **self._meta()}
            if row.get("icon"):
                rec["format"] = {"page_icon": row["icon"]}
            if content:
                rec["content"] = content
            self.records.append(("block", rec))
        ids = list(schema)
        title_first = ["title", *(x for x in ids if x != "title")]
        col = {
            "id": cid, "name": [[db["name"]]] if db.get("name") else [], "schema": schema,
            "format": {"collection_page_properties": [{"property": k, "visible": True} for k in title_first if k != "title"]},
            "parent_id": block_id, "parent_table": "block", "alive": True, "space_id": self.space_id, "template_pages": [],
        }
        if db.get("description"):
            col["description"] = [[db["description"]]]
        self.records.append(("collection", col))
        view_ids: list[str] = []
        for v in db.get("views") or [{"type": "table"}]:
            vid = self.new_id()
            fmt, query2 = _view_defaults(v, schema, title_first)
            fmt["collection_pointer"] = {"id": cid, "table": "collection", "spaceId": self.space_id}
            self.records.append(("collection_view", {
                "id": vid, "type": v["type"], "name": v.get("name") or VIEW_NAMES.get(v["type"], "보기"), "format": fmt,
                "query2": query2, "parent_id": block_id, "parent_table": "block", "alive": True,
                "space_id": self.space_id, "page_sort": list(row_ids),
            }))
            view_ids.append(vid)
        return cid, view_ids

    def _property(self, p: dict) -> dict:
        out: dict = {"name": p["name"], "type": p["type"]}
        if p["type"] == "status":
            if p.get("options"):
                opts = []
                for i, o in enumerate(p["options"]):
                    value = o if isinstance(o, str) else o["value"]
                    if isinstance(o, str):
                        color = "default" if i == 0 else "green" if _DONE.search(value) else "blue"
                    else:
                        color = o.get("color") or "default"
                    opts.append({"id": self.new_id(), "value": value, "color": color})
            else:
                opts = [{"id": self.new_id(), "value": v, "color": c}
                        for v, c in (("시작 전", "default"), ("진행 중", "blue"), ("완료", "green"))]

            def group_of(v: str) -> int:
                if _DONE.search(v):
                    return 2
                return 1 if _DOING.search(v) and not _NOT_STARTED.search(v) else 0

            out["options"] = opts
            out["groups"] = [
                {"id": self.new_id(), "name": name, "color": color, "optionIds": [o["id"] for o in opts if group_of(o["value"]) == gi]}
                for gi, (name, color) in enumerate((("할 일", "gray"), ("진행 중", "blue"), ("완료", "green")))
            ]
            out["defaultOption"] = opts[0]["value"] if opts else None
        elif p["type"] in ("select", "multi_select"):
            out["options"] = [
                {"id": self.new_id(), "value": o, "color": COLORS[(i + 1) % len(COLORS)]} if isinstance(o, str)
                else {"id": self.new_id(), "value": o["value"], "color": o.get("color") or COLORS[(i + 1) % len(COLORS)]}
                for i, o in enumerate(p.get("options") or [])
            ]
        elif p["type"] == "number":
            out["number_format"] = p.get("number_format") or "number"
        return out


def _view_defaults(v: dict, schema: dict, title_first: list[str]) -> tuple[dict, dict]:
    visible_list = v.get("visible")

    def visible(p: str) -> bool:
        return p == "title" or (p in visible_list if visible_list is not None else v["type"] == "table")

    query2: dict = {}
    if v.get("sort"):
        query2["sort"] = v["sort"]
    t = v["type"]
    if t == "table":
        return {"table_properties": [{"property": p, "visible": visible(p),
                                      "width": DEFAULT_TITLE_WIDTH if p == "title" else DEFAULT_COLUMN_WIDTH} for p in title_first],
                "table_wrap": True}, query2
    if t == "board":
        gid = v.get("group_by") or next((p for p in title_first if schema.get(p, {}).get("type") in ("status", "select")), None)
        prop = schema.get(gid) if gid else None
        fmt: dict = {}
        if gid and prop:
            by = {"type": prop["type"], "property": gid, "hideEmptyGroups": False}
            by.update({"groupBy": "option", "sort": {"type": "ascending"}} if prop["type"] == "status" else {"sort": {"type": "manual"}})
            fmt["board_columns_by"] = by
        fmt.update({"board_properties": [{"property": p, "visible": visible(p)} for p in title_first],
                    "board_cover": {"type": "page_cover"}, "board_cover_size": "medium", "board_cover_aspect": "cover", "table_wrap": True})
        q = {**query2, **({"group_by": gid} if gid else {}), "aggregations": [{"aggregator": "count", "enforceMaxAggregationLimit": True}]}
        return fmt, q
    if t == "gallery":
        return {"gallery_properties": [{"property": p, "visible": visible(p)} for p in title_first],
                "gallery_cover": {"type": "page_content_first"}, "gallery_cover_size": "medium", "gallery_cover_aspect": "cover"}, query2
    if t == "list":
        return {"list_properties": [{"property": p, "visible": visible(p)} for p in title_first]}, query2
    return {f"{t}_properties": [{"property": p, "visible": visible(p)} for p in title_first]}, query2
