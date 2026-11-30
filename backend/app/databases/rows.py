"""데이터베이스 행 RPC: 행 복제와 CSV 가져오기(원본 api/modules/dbstruct.ts의 duplicateDatabaseRows,
database.ts의 importCsvToCollection·parseCsv). 쓰기는 모두 `apply_as_user`(권한 검사 포함)로 한다."""
import copy
import re
import secrets
import string
from typing import Any

from app.databases.common import apply_as_user, record_map_of, require_user, rows_of
from app.databases.propaccess import writable_copy_values
from app.databases.rules import can_edit_database_content
from app.databases.subitems import child_ids_of, descendant_ids, encode_relation, parent_map, subitem_config_of
from app.records.pages import child_blocks
from app.records.permissions import Lookup, effective_role, role_at_least
from app.records.richtext import to_plain_text
from app.records.store import new_id, now_ms
from app.rpc.errors import NotFoundError, PayloadTooLargeError, PermissionDenied, ValidationError
from app.rpc.registry import RpcContext, rpc

UNTITLED = "제목 없음"
MAX_DUPLICATE_ROWS = 100
MAX_COPY_BLOCKS = 20_000
MAX_CSV_LINES = 10_001  # 머리글 포함
MAX_CSV_COLUMNS = 200
DATABASE_BLOCK_TYPES = ("collection_view", "collection_view_page")
# 복사할 때 가져가지 않는 서버 관리·공유 필드
_NOT_COPIED = ("version", "applied_tx_ids", "permissions", "discussions")
_CHECKED = re.compile(r"(yes|true|1|checked)", re.IGNORECASE)
_ID_CHARS = string.ascii_lowercase + string.digits


def _str(value: Any) -> str:
    return value if isinstance(value, str) else ""


# ---------- CSV ----------

class CsvTooLarge(Exception):
    """parse_csv가 한도를 넘어 해석을 도중에 멈췄다."""


def parse_csv(text: str, max_rows: int | None = None, max_cols: int | None = None) -> list[list[str]]:
    """RFC 4180 비슷한 CSV 해석기(따옴표, `""`, CRLF). 모두 빈 줄은 버린다(원본 parseCsv).
    `max_rows`(비지 않은 줄 수)를 넘기거나 첫 줄(머리글)이 `max_cols`열을 넘으면 `CsvTooLarge`로 바로 멈춘다.
    머리글 아래 줄의 넘치는 열은 어차피 쓰지 않으므로 담지 않는다."""
    rows: list[list[str]] = []
    row: list[str] = []
    cell: list[str] = []
    quoted = False
    i, n = 0, len(text)

    def push_cell() -> None:
        if max_cols is not None and len(row) >= max_cols:
            if not rows:
                raise CsvTooLarge
            return
        row.append("".join(cell))

    def end_row() -> None:
        nonlocal row
        push_cell()
        if any(c.strip() for c in row):
            rows.append(row)
            if max_rows is not None and len(rows) > max_rows:
                raise CsvTooLarge
        row = []

    while i < n:
        ch = text[i]
        i += 1
        if quoted:
            if ch == '"' and i < n and text[i] == '"':
                cell.append('"')
                i += 1
            elif ch == '"':
                quoted = False
            else:
                cell.append(ch)
        elif ch == '"':
            quoted = True
        elif ch == ",":
            push_cell()
            cell = []
        elif ch in "\r\n":
            if ch == "\r" and i < n and text[i] == "\n":
                i += 1
            end_row()
            cell = []
        else:
            cell.append(ch)
    if cell or row:
        end_row()
    return rows


def _pointer(table: str, rec_id: str, space_id: str | None) -> dict:
    return {"table": table, "id": rec_id, "spaceId": space_id}


# ---------- duplicateDatabaseRows ----------

async def _copy_content_ops(lookup: Lookup, src: dict, args: dict, space_id: str | None, uid: str, now: int,
                            budget: list[int], ops: list[dict]) -> None:
    """행 본문(중첩 블록)을 새 ID로 복사하는 연산을 부모가 먼저 오는 순서로 `ops`에 더하고, 복사한 블록들의 ID를
    `args["content"]`에 넣는다. 하위 페이지는 빈 페이지로 복사하고 하위 데이터베이스 블록은 복사하지 않는다."""
    queue: list[tuple[dict, dict]] = [(src, args)]
    while queue:
        parent_src, parent_args = queue.pop(0)
        content: list[str] = []
        for b in await child_blocks(lookup, parent_src):
            budget[0] += 1
            if budget[0] > MAX_COPY_BLOCKS:
                raise PayloadTooLargeError("너무 커서 복제할 수 없습니다.")
            if b.get("type") in DATABASE_BLOCK_TYPES:
                continue
            nid = new_id()
            rest = {k: copy.deepcopy(v) for k, v in b.items() if k not in _NOT_COPIED and k != "content"}
            child_args = {
                **rest, "id": nid, "parent_id": parent_args["id"], "parent_table": "block", "space_id": space_id,
                "created_time": now, "created_by_id": uid, "last_edited_time": now, "last_edited_by_id": uid,
                "copied_from": b["id"],
            }
            ops.append({"pointer": _pointer("block", nid, space_id), "path": [], "command": "set", "args": child_args})
            content.append(nid)
            if b.get("type") != "page":
                queue.append((b, child_args))
        if content:
            parent_args["content"] = content
        else:
            parent_args.pop("content", None)


@rpc("duplicateDatabaseRows")
async def duplicate_database_rows(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """행을 복제한다. 하위 항목이 켜져 있으면 그 아래 하위 항목도 함께 복제해 복사본끼리 연결한다.
    직접 정렬하는 보기에서는 복사본이 원본 바로 뒤에 놓인다."""
    uid = require_user(ctx)
    raw = body.get("rowIds")
    ids = list(dict.fromkeys(x for x in (raw if isinstance(raw, list) else []) if isinstance(x, str)))[:MAX_DUPLICATE_ROWS]
    if not ids:
        raise ValidationError("복제할 행을 고르세요.")
    lookup = Lookup(ctx.db)
    not_found = NotFoundError("행을 찾을 수 없습니다.")
    first = await lookup.block(ids[0])
    if not first or first.get("parent_table") != "collection" or await effective_role(lookup, first["id"], uid) == "none":
        raise not_found
    col = await lookup.collection(first.get("parent_id"))
    if not col:
        raise not_found
    space_id = first.get("space_id")
    cfg = subitem_config_of(col)
    requested: list[dict] = []
    for rid in ids:
        r = await lookup.block(rid)
        if (r and r.get("alive") and r.get("parent_table") == "collection" and r.get("parent_id") == col["id"]
                and await effective_role(lookup, r["id"], uid) != "none"):
            requested.append(r)
    if not requested:
        raise not_found
    parent = parent_map(await rows_of(ctx.db, col["id"]), cfg) if cfg else {}
    requested_ids = {r["id"] for r in requested}

    def is_root(r: dict) -> bool:
        # 요청한 다른 행 아래에 있는 행은 그 행의 하위 트리로 함께 복사한다
        p = parent.get(r["id"])
        for _ in range(50):
            if not p:
                return True
            if p in requested_ids:
                return False
            p = parent.get(p)
        return True

    roots = [r for r in requested if is_root(r)]
    root_ids = {r["id"] for r in roots}
    to_copy = [r["id"] for r in roots]
    if cfg:
        for did in descendant_ids([r["id"] for r in roots], parent):
            if await effective_role(lookup, did, uid) != "none":
                to_copy.append(did)
    id_map = {old: new_id() for old in to_copy}
    ops: list[dict] = []
    content_ops: list[dict] = []
    budget = [0]
    now = now_ms()
    for old_id in to_copy:
        row = await lookup.block(old_id)
        if not row:
            continue
        nid = id_map[old_id]
        # 복제하는 사람이 원본에서 볼 수 없었거나 새 페이지에서 편집할 수 없는 값은 두고 간다
        props = copy.deepcopy(await writable_copy_values(lookup, row, row.get("properties"), uid) or {})
        if old_id in root_ids:
            props["title"] = [[f"{to_plain_text(row.get('properties', {}).get('title')) or UNTITLED} (1)"]]
        if cfg:
            kids = [id_map[k] for k in child_ids_of(row, cfg) if k in id_map]
            if kids:
                props[cfg.property] = encode_relation(kids, space_id)
            else:
                props.pop(cfg.property, None)
            p = parent.get(old_id)
            if p and p in id_map:
                props[cfg.inverse] = encode_relation([id_map[p]], space_id)
        args = {
            **{k: copy.deepcopy(v) for k, v in row.items() if k not in _NOT_COPIED and k != "content"},
            "id": nid, "properties": props, "created_time": now, "created_by_id": uid, "last_edited_time": now,
            "last_edited_by_id": uid, "copied_from": old_id,
        }
        await _copy_content_ops(lookup, row, args, space_id, uid, now, budget, content_ops)
        ops.append({"pointer": _pointer("block", nid, space_id), "path": [], "command": "set", "args": args})
    ops.extend(content_ops)
    # 하위 항목인 맨 위 행의 복사본은 원래 부모의 하위 항목 목록 안, 원본 바로 뒤로 들어간다
    if cfg:
        parent_kids: dict[str, list[str]] = {}
        for r in roots:
            p = parent.get(r["id"])
            pr = await lookup.block(p) if p else None
            if not pr:
                continue
            kids = parent_kids.setdefault(pr["id"], child_ids_of(pr, cfg))
            at = kids.index(r["id"]) if r["id"] in kids else -1
            kids.insert(len(kids) if at < 0 else at + 1, id_map[r["id"]])
        for pid, kids in parent_kids.items():
            ops.append({"pointer": _pointer("block", pid, space_id), "path": ["properties", cfg.property],
                        "command": "set", "args": encode_relation(kids, space_id)})
    # 직접 정렬하는 보기: 복사본을 원본 바로 뒤에
    host = await lookup.block(col.get("parent_id"))
    for vid in (host or {}).get("view_ids") or []:
        v = await lookup.get("collection_view", vid)
        if not v or not v.get("page_sort") or not can_edit_database_content(await effective_role(lookup, v.get("parent_id"), uid)):
            continue
        order = list(v["page_sort"])
        changed = False
        for old_id in to_copy:
            if old_id in order:
                order.insert(order.index(old_id) + 1, id_map[old_id])
                changed = True
        if changed:
            ops.append({"pointer": _pointer("collection_view", v["id"], space_id), "path": ["page_sort"],
                        "command": "set", "args": order})
    changes = await apply_as_user(ctx, uid, space_id, ops)
    return {"rowIds": [id_map[r["id"]] for r in roots], "recordMap": await record_map_of(ctx.db, uid, changes)}


# ---------- importCsvToCollection ----------

def _new_property_id(taken: set[str]) -> str:
    while True:
        pid = "".join(secrets.choice(_ID_CHARS) for _ in range(4))
        if pid not in taken:
            return pid


def _csv_value(prop: dict | None, val: str) -> list:
    kind = prop.get("type") if isinstance(prop, dict) else None
    if kind == "checkbox":
        return [["Yes" if _CHECKED.fullmatch(val) else "No"]]
    if kind == "multi_select":
        return [[",".join(s for s in (x.strip() for x in val.split(",")) if s)]]
    return [[val]]


@rpc("importCsvToCollection")
async def import_csv_to_collection(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """CSV를 데이터 소스의 행으로 가져온다(첫 열은 제목, 모르는 머리글은 새 텍스트 속성)."""
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    c = await lookup.collection(_str(body.get("collectionId")))
    if not c or c.get("alive") is False or not role_at_least(await effective_role(lookup, c.get("parent_id"), uid), "read_and_write"):
        raise PermissionDenied("이 데이터베이스를 편집할 권한이 없습니다.")
    try:
        table = parse_csv(_str(body.get("csv")), MAX_CSV_LINES, MAX_CSV_COLUMNS)
    except CsvTooLarge:
        table = None
    if table is not None and not table:
        return {"rows": 0}
    if table is None:
        raise PayloadTooLargeError("CSV가 너무 큽니다. 최대 10,000행, 200열까지 가져올 수 있습니다.")
    header, *lines = table
    space_id = c.get("space_id")
    schema = c.get("schema") if isinstance(c.get("schema"), dict) else {}
    ops: list[dict] = []
    by_name = {p["name"].lower(): pid for pid, p in schema.items() if isinstance(p, dict) and isinstance(p.get("name"), str)}
    taken = set(schema)
    col_ids: list[str] = []
    new_props: dict[str, dict] = {}
    for i, h in enumerate(header):
        if i == 0:
            col_ids.append("title")
            continue
        name = h.strip()
        existing = by_name.get(name.lower())
        if existing:
            col_ids.append(existing)
            continue
        pid = _new_property_id(taken)
        taken.add(pid)
        prop = {"name": name or f"열 {i + 1}", "type": "text"}
        new_props[pid] = prop
        ops.append({"pointer": _pointer("collection", c["id"], space_id), "path": ["schema", pid], "command": "set", "args": prop})
        by_name[prop["name"].lower()] = pid
        col_ids.append(pid)
    now = now_ms()
    for ri, cells in enumerate(lines):
        rid = new_id()
        properties: dict[str, list] = {}
        for ci, pid in enumerate(col_ids):
            val = (cells[ci] if ci < len(cells) else "").strip()
            if val:
                properties[pid] = _csv_value(new_props.get(pid) or schema.get(pid), val)
        ops.append({"pointer": _pointer("block", rid, space_id), "path": [], "command": "set", "args": {
            "id": rid, "type": "page", "properties": properties, "parent_id": c["id"], "parent_table": "collection",
            "space_id": space_id, "alive": True, "created_time": now + ri, "created_by_id": uid,
            "created_by_table": "lit_user", "last_edited_time": now + ri, "last_edited_by_id": uid,
            "last_edited_by_table": "lit_user",
        }})
    await apply_as_user(ctx, uid, space_id, ops)
    return {"rows": len(lines)}
