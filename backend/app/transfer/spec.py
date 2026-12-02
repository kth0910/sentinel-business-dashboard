"""선언형 블록 명세(spec) → 레코드 `set` 연산: 원본 content/spec.ts의 OpsBuilder.

명세는 dict다:
  {"type": 블록 형식, "text": 글자 또는 리치 텍스트, "props": {...}, "format": {...}, "children": [명세...],
   "icon", "cover", "checked", "language", "table": [[칸...]...], "table_header": bool, "url",
   "db": 데이터베이스 명세, "id": 미리 정한 블록 ID}
데이터베이스 명세: {"name", "schema": {속성 ID: {"name", "type", "options"?, "number_format"?}},
  "rows": [{"values": {속성 ID: 값}, "children": [명세...]}], "views": [{"type", "name"}]}

부르는 쪽이 목록에 넣는 연산(개인 페이지 목록·부모 content)을 더해 `apply_as_user` 한 번으로 쓴다.
"""
import secrets
import string
from typing import Any

from app.records.store import new_id, now_ms

DEFAULT_TITLE_WIDTH = 280
DEFAULT_COLUMN_WIDTH = 200
COLORS = ["default", "gray", "brown", "orange", "yellow", "green", "blue", "purple", "pink", "red"]
MEDIA_TYPES = ("image", "video", "audio", "file", "pdf", "bookmark", "embed")
DATABASE_TYPES = ("collection_view", "collection_view_page")
VIEW_NAMES = {"table": "표", "board": "보드", "gallery": "갤러리", "list": "리스트", "calendar": "캘린더", "timeline": "타임라인"}
_PROP_CHARS = string.ascii_letters + string.digits


def short_prop_id() -> str:
    return "".join(secrets.choice(_PROP_CHARS) for _ in range(4))


def rt(v: Any) -> list:
    """글자 또는 리치 텍스트 → 리치 텍스트."""
    if v is None:
        return []
    if isinstance(v, str):
        return [[v]] if v else []
    return v


def default_status_schema() -> dict:
    not_started = {"id": new_id(), "value": "시작 전", "color": "default"}
    in_progress = {"id": new_id(), "value": "진행 중", "color": "blue"}
    done = {"id": new_id(), "value": "완료", "color": "green"}
    return {
        "options": [not_started, in_progress, done],
        "groups": [
            {"id": new_id(), "name": "할 일", "color": "gray", "optionIds": [not_started["id"]]},
            {"id": new_id(), "name": "진행 중", "color": "blue", "optionIds": [in_progress["id"]]},
            {"id": new_id(), "name": "완료", "color": "green", "optionIds": [done["id"]]},
        ],
        "defaultOption": not_started["value"],
    }


def _status_group(v: str) -> int:
    low = v.lower()
    if any(w in low for w in ("done", "complete", "finished", "launched", "shipped", "완료", "끝")):
        return 2
    if "not started" not in low and any(w in low for w in ("progress", "doing", "active", "review", "started", "진행", "검토")):
        return 1
    return 0


def build_property(p: dict) -> dict:
    out: dict = {"name": p.get("name") or "", "type": p["type"]}
    opts = p.get("options") or []
    if p["type"] == "status":
        s = default_status_schema()
        if opts:
            options = [{"id": new_id(), "value": v, "color": "default" if i == 0 else ("green" if _status_group(v) == 2 else "blue")}
                       for i, v in enumerate(opts)]
            out["options"] = options
            out["groups"] = [{**g, "optionIds": [o["id"] for o in options if _status_group(o["value"]) == gi]}
                             for gi, g in enumerate(s["groups"])]
            out["defaultOption"] = options[0]["value"]
        else:
            out.update(s)
    elif p["type"] in ("select", "multi_select"):
        out["options"] = [{"id": new_id(), "value": v, "color": COLORS[(i + 1) % len(COLORS)]} for i, v in enumerate(opts)]
    elif p["type"] == "number":
        out["number_format"] = p.get("number_format") or "number"
    return out


def _clean_option(v: Any) -> str:
    return str(v).replace(",", " ").strip()


def _number_text(n: float) -> str:
    return str(int(n)) if float(n).is_integer() and abs(n) < 1e15 else repr(float(n))


def encode_row_value(prop: dict, v: Any) -> list | None:
    """원본 encodeRowValue: 행 값 → 저장 모양(리치 텍스트). 비면 None."""
    if v is None or v == "" or v == []:
        return None
    kind = prop.get("type")
    if kind in ("title", "text", "url", "email", "phone_number"):
        return [[str(v)]]
    if kind == "number":
        if isinstance(v, bool):
            return None
        if isinstance(v, (int, float)):
            n = float(v)
        else:
            from app.transfer.table import parse_number

            n = parse_number(str(v))
            if n is None:
                return None
        return None if n != n or n in (float("inf"), float("-inf")) else [[_number_text(n)]]
    if kind == "checkbox":
        if isinstance(v, bool):
            return [["Yes" if v else "No"]]
        from app.transfer.table import _CHECKED

        return [["Yes" if _CHECKED.match(str(v).strip()) else "No"]]
    if kind in ("select", "status"):
        name = _clean_option(v[0] if isinstance(v, list) and v else v)
        return [[name]] if name else None
    if kind == "multi_select":
        names = [_clean_option(x) for x in (v if isinstance(v, list) else str(v).split(","))]
        names = [n for n in names if n]
        return [[",".join(names)]] if names else None
    if kind == "date":
        if isinstance(v, dict) and isinstance(v.get("date"), str):
            val = ({"type": "daterange", "start_date": v["date"], "end_date": v["end"]} if isinstance(v.get("end"), str)
                   else {"type": "date", "start_date": v["date"]})
        else:
            val = {"type": "date", "start_date": str(v)}
        return [["‣", [["d", val]]]]
    return [[str(v)]]


class OpsBuilder:
    """새 레코드의 `set` 연산을 모은다. `block_count`는 만든 블록 수(행 포함)."""

    def __init__(self, space_id: str, user_id: str, now: int | None = None):
        self.space_id = space_id
        self.user_id = user_id
        self.now = now if now is not None else now_ms()
        self.ops: list[dict] = []
        self.block_count = 0

    def _set(self, table: str, rec_id: str, value: dict) -> None:
        self.ops.append({"pointer": {"table": table, "id": rec_id, "spaceId": self.space_id}, "path": [],
                         "command": "set", "args": value})

    def _meta(self) -> dict:
        return {
            "space_id": self.space_id, "alive": True,
            "created_time": self.now, "created_by_id": self.user_id, "created_by_table": "lit_user",
            "last_edited_time": self.now, "last_edited_by_id": self.user_id, "last_edited_by_table": "lit_user",
        }

    def block(self, spec: dict, parent_id: str, parent_table: str, extra: dict | None = None) -> str:
        """명세의 블록(과 하위 트리)을 만들고 새 ID를 돌려준다. 부모 연산이 자식보다 먼저 나온다."""
        extra = extra or {}
        bid = extra.get("id") or spec.get("id") or new_id()
        self.block_count += 1
        btype = spec["type"]
        properties: dict = dict(spec.get("props") or {})
        fmt: dict = dict(spec.get("format") or {})
        if "text" in spec and btype not in DATABASE_TYPES:
            properties["title"] = rt(spec["text"])
        if btype == "to_do":
            properties["checked"] = [["Yes" if spec.get("checked") else "No"]]
        if btype == "code":
            properties["language"] = [[spec.get("language") or "Plain Text"]]
        if spec.get("icon"):
            fmt["page_icon"] = spec["icon"]
        if spec.get("cover"):
            fmt["page_cover"] = spec["cover"]
            fmt["page_cover_position"] = 0.5
        if spec.get("url") and btype in MEDIA_TYPES:
            properties["source"] = [[spec["url"]]]
            if btype == "bookmark":
                properties["link"] = [[spec["url"]]]
            else:
                fmt["display_source"] = spec["url"]
        value: dict = {"type": btype, "properties": properties, "format": fmt, "parent_id": parent_id,
                       "parent_table": parent_table, **self._meta(), **extra, "id": bid}
        idx = len(self.ops)
        self._set("block", bid, value)  # 부모가 먼저: 자리를 잡아 두고 내용을 채운다
        content: list[str] = []
        if btype == "table" and spec.get("table"):
            cols = []
            width = max(1, *(len(r) for r in spec["table"]))
            while len(cols) < width:
                c = short_prop_id()
                if c not in cols:
                    cols.append(c)
            fmt["table_block_column_order"] = cols
            fmt["table_block_column_header"] = spec.get("table_header") is not False
            fmt["table_block_row_header"] = False
            for row in spec["table"]:
                rid = new_id()
                self.block_count += 1
                props = {cols[i]: rt(cell) for i, cell in enumerate(row) if cell is not None}
                self._set("block", rid, {"id": rid, "type": "table_row", "properties": props, "parent_id": bid,
                                         "parent_table": "block", **self._meta()})
                content.append(rid)
        elif btype in DATABASE_TYPES and spec.get("db"):
            cid, view_ids = self.database(spec["db"], bid)
            value["collection_id"] = cid
            value["view_ids"] = view_ids
            properties.pop("title", None)
        else:
            content = [self.block(c, bid, "block") for c in spec.get("children") or []]
        if content:
            value["content"] = content
        if not fmt:
            value.pop("format")
        if not properties:
            value.pop("properties")
        self.ops[idx]["args"] = value
        return bid

    def database(self, db: dict, block_id: str) -> tuple[str, list[str]]:
        """데이터베이스 블록의 collection·보기·행을 만든다."""
        cid = new_id()
        schema = {pid: build_property(p) for pid, p in db["schema"].items()}
        title_first = ["title", *[p for p in schema if p != "title"]]
        self._set("collection", cid, {
            "id": cid, "name": [[db["name"]]] if db.get("name") else [], "schema": schema,
            "format": {"collection_page_properties": [{"property": p, "visible": True} for p in title_first if p != "title"]},
            "parent_id": block_id, "parent_table": "block", "alive": True, "space_id": self.space_id, "template_pages": [],
        })
        row_ids: list[str] = []
        for i, row in enumerate(db.get("rows") or []):
            rid = row.get("id") or new_id()
            row_ids.append(rid)
            props: dict = {}
            for pid, v in (row.get("values") or {}).items():
                prop = schema.get(pid)
                enc = encode_row_value(prop, v) if prop else None
                if enc:
                    props[pid] = enc
            self.block_count += 1
            idx = len(self.ops)
            # 행마다 만든 시각을 1ms씩 늘려 원래 순서를 지킨다
            meta = {**self._meta(), "created_time": self.now + i, "last_edited_time": self.now + i}
            rec = {"id": rid, "type": "page", "properties": props, "parent_id": cid, "parent_table": "collection", **meta}
            self._set("block", rid, rec)
            content = [self.block(c, rid, "block") for c in row.get("children") or []]
            if content:
                self.ops[idx]["args"] = {**rec, "content": content}
        view_ids = []
        for v in db.get("views") or [{"type": "table"}]:
            vid = new_id()
            view_ids.append(vid)
            self._set("collection_view", vid, {
                "id": vid, "type": v["type"], "name": v.get("name") or VIEW_NAMES.get(v["type"], "보기"),
                **_view_defaults(v, title_first), "parent_id": block_id, "parent_table": "block", "alive": True,
                "space_id": self.space_id, "page_sort": row_ids,
            })
        return cid, view_ids


def _view_defaults(v: dict, title_first: list[str]) -> dict:
    if v["type"] == "table":
        return {"format": {"table_properties": [
            {"property": p, "visible": True, "width": DEFAULT_TITLE_WIDTH if p == "title" else DEFAULT_COLUMN_WIDTH}
            for p in title_first], "table_wrap": True}, "query2": {}}
    key = f"{v['type']}_properties"
    return {"format": {key: [{"property": p, "visible": p == "title"} for p in title_first]}, "query2": {}}
