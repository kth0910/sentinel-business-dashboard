"""가져오기 RPC: 원본 api/modules/import.ts의 importFiles·previewCsv·mergeCsv.

흐름: 화면이 `/api/upload`로 먼저 올린 파일(올린 사람만 읽을 수 있다)을 받아, 읽기·해석은 스레드에서(동시 2개),
ZIP 안 그림은 파일 저장소에 넣고, 블록 명세를 연산으로 바꿔 `apply_as_user` 한 번으로 쓴다(guard·파일 참조 검사).

지원 형식은 Markdown·텍스트·HTML·CSV·TSV와 그것들을 담은 ZIP뿐이다(Word·PDF·Excel·Evernote 등은 400).
CSV 해석은 `app.databases.rows.parse_csv`를 함께 쓴다. `importCsvToCollection`(붙여 넣은 CSV를 그대로 행으로)과 달리
mergeCsv는 열 짝짓기·형식 변환(숫자·날짜·선택 옵션 추가)을 한다.
"""
from typing import Any

from app.config import get_settings
from app.databases.budget import spend_copy_budget
from app.databases.common import apply_as_user, record_map_of, require_user
from app.databases.propaccess import redact_database_record
from app.files.rules import file_id_from_url, is_file_id, path_of, sniff
from app.files.routes import QUOTA_MESSAGE
from app.files.store import file_row, store_bytes, upload_root, used_bytes
from app.records.permissions import Lookup, effective_role, is_space_member, role_at_least
from app.records.seed import space_view_of
from app.records.store import new_id, now_ms
from app.rpc.errors import NotFoundError, PayloadTooLargeError, PermissionDenied, RateLimitedError, ValidationError
from app.rpc.registry import RpcContext, rpc
from app.transfer import limits
from app.transfer.parsectx import MAX_BLOCKS, TOO_LARGE, ImportTooLarge, ParseCtx
from app.transfer.spec import COLORS, OpsBuilder, encode_row_value, short_prop_id
from app.transfer.table import (
    CSV_COLUMN_TYPES, TOO_LARGE as CSV_TOO_LARGE, TableTooLarge, clean_types, header_names, infer_column_type,
    parse_date_cell, parse_table,
)
from app.transfer.zipin import (
    IMAGE_EXT, TEXT_EXTS, count_pages, decode_text, ext_of, page_from_text, replace_image_urls, zip_specs,
)
from app.transfer.ziputil import ZipBudget, ZipError

MAX_FILES = 20
MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_REQUEST_BYTES = 100 * 1024 * 1024  # 한 번에 읽을 올린 파일 합계(메모리)
IMPORT_LIMIT = 120  # 12시간에 가져올 파일 수(원본)
IMPORT_WINDOW_MS = 12 * 3600_000
MERGEABLE = ("title", "text", "number", "select", "multi_select", "status", "date", "checkbox", "url", "email", "phone_number")
UNSUPPORTED = "이 형식은 아직 가져올 수 없습니다. Markdown, 텍스트, HTML, CSV, TSV, ZIP 파일을 올려 주세요."
NOT_MEMBER = "이 워크스페이스의 멤버가 아닙니다."
RATE_LIMITED = "최근에 파일을 많이 가져왔습니다. 몇 시간 뒤에 다시 시도해 주세요."
UPLOAD_NOT_FOUND = "올린 파일을 찾을 수 없습니다: {name}"
FILE_TOO_LARGE = "{name} 파일이 너무 큽니다. 50MB까지 가져올 수 있습니다."
PREVIEW_PER_MINUTE = 30
PREVIEW_LIMITED = "CSV 미리 보기를 너무 자주 요청했습니다. 잠시 뒤에 다시 시도해 주세요."
REQUEST_TOO_LARGE ="한 번에 가져올 파일이 너무 큽니다. 100MB 이하로 나누어 가져오세요."


def _str(v: Any) -> str:
    return v if isinstance(v, str) else ""


def _name_of(v: Any) -> str:
    name = _str(v).replace("\\", "/").split("/")[-1].strip()
    return name[:255] or "파일"


async def _member_space(lookup: Lookup, space_id: str, uid: str) -> dict:
    space = await lookup.space(space_id)
    if not space or not is_space_member(space, uid):
        raise PermissionDenied(NOT_MEMBER)
    return space


def _rate_limit(uid: str, n: int) -> None:
    if not limits.hit(f"import:{uid}", IMPORT_LIMIT, IMPORT_WINDOW_MS, n):
        raise RateLimitedError(RATE_LIMITED)


async def _upload(ctx: RpcContext, f: Any, uid: str) -> dict:
    """요청이 가리키는 올린 파일: {name, ext, path, size}. 올린 사람이 아니면 없는 것처럼 404."""
    f = f if isinstance(f, dict) else {}
    name = _name_of(f.get("name"))
    url = _str(f.get("url")) or _str(f.get("id"))
    fid = file_id_from_url(url) or (url.lower() if is_file_id(url.lower()) else None)
    row = await file_row(ctx.db, fid) if fid else None
    if not row or row["user_id"] != uid:
        raise NotFoundError(UPLOAD_NOT_FOUND.format(name=name))
    ext = ext_of(name)
    is_zip = ext == "zip" or row["mime"] in ("application/zip", "application/x-zip-compressed")
    if not is_zip and ext not in TEXT_EXTS:
        raise ValidationError(UNSUPPORTED)
    if row["size"] > MAX_FILE_BYTES:
        raise PayloadTooLargeError(FILE_TOO_LARGE.format(name=name))
    return {"name": name, "ext": "zip" if is_zip else ext, "path": path_of(upload_root(), row["id"]), "size": row["size"]}


def _read(path) -> bytes:
    if not path.is_file():
        raise FileNotFoundError
    return path.read_bytes()


# ---------------------------------------------------------------- importFiles

def _parse_files(uploads: list[dict], csv_types: dict[int, str]) -> tuple[list[dict], list[tuple[str, str, bytes]]]:
    """스레드에서: 파일들을 읽어 명세로. 모든 파일이 블록 예산 하나를 나눠 쓴다."""
    budget = [MAX_BLOCKS]
    zb = ZipBudget()  # ZIP 여러 개도 풀기 상한 하나를 나눠 쓴다
    specs: list[dict] = []
    images: list[tuple[str, str, bytes]] = []
    for u in uploads:
        try:
            data = _read(u["path"])
        except OSError:
            raise _UserError(NotFoundError(UPLOAD_NOT_FOUND.format(name=u["name"]))) from None
        if u["ext"] == "zip":
            try:
                got, imgs = zip_specs(data, budget, zb)
            except ZipError as e:
                raise _UserError(ValidationError(f"{u['name']}: {e}")) from None
            # 여러 ZIP의 그림 표가 겹치지 않게 번호를 다시 붙인다
            renamed = {}
            for tok, path, raw in imgs:
                new_tok = f"zip-image:{len(images)}"
                renamed[tok] = new_tok
                images.append((new_tok, path, raw))
            _retoken(got, renamed)
            specs.extend(got)
        else:
            specs.append(page_from_text(u["name"], decode_text(data), ParseCtx(budget=budget), csv_types))
    return specs, images


def _retoken(specs: list[dict], renamed: dict[str, str]) -> None:
    if not renamed:
        return
    stack = [specs]
    while stack:
        for s in stack.pop():
            if isinstance(s.get("url"), str) and s["url"] in renamed:
                s["url"] = renamed[s["url"]]
            if s.get("children"):
                stack.append(s["children"])
            for row in (s.get("db") or {}).get("rows") or []:
                if row.get("children"):
                    stack.append(row["children"])


class _UserError(Exception):
    """스레드 안에서 난 RPC 오류를 감싸 이벤트 루프 쪽으로 넘긴다."""

    def __init__(self, err: Exception):
        super().__init__(str(err))
        self.err = err


async def _run_parse(fn, *args):
    try:
        return await limits.run_heavy(fn, *args)
    except _UserError as e:
        raise e.err from None
    except ImportTooLarge:
        raise PayloadTooLargeError(TOO_LARGE) from None
    except TableTooLarge:
        raise PayloadTooLargeError(CSV_TOO_LARGE) from None
    except RecursionError:
        raise PayloadTooLargeError(TOO_LARGE) from None


async def _store_images(ctx: RpcContext, uid: str, space_id: str, images: list[tuple[str, str, bytes]]) -> dict[str, str]:
    """ZIP 안 그림을 파일 저장소에 넣는다(형식을 바이트로 확인, 용량 한도 안에서). 표 → 주소."""
    keep = []
    for tok, path, raw in images:
        mime = sniff(raw[:64])
        if mime and mime.startswith("image/") and IMAGE_EXT.search(path):
            keep.append((tok, path, raw, mime))
    if not keep:
        return {}
    quota = get_settings().upload_user_quota_bytes
    if quota > 0 and await used_bytes(ctx.db, uid) + sum(len(k[2]) for k in keep) > quota:
        raise PayloadTooLargeError(QUOTA_MESSAGE)
    urls: dict[str, str] = {}
    for tok, path, raw, mime in keep:
        stored = await store_bytes(ctx.db, path.split("/")[-1], raw, uid, space_id, mime)  # 저장하며 커밋한다(쓰기 전)
        urls[tok] = stored.url
    return urls


async def _import_target(ctx: RpcContext, lookup: Lookup, uid: str, space: dict, parent: Any) -> tuple[str, str, str | None, dict | None]:
    """(부모 ID, 부모 표, 뒤에 넣을 블록, 내 space_view)."""
    parent = parent if isinstance(parent, dict) else {}
    if parent.get("kind") == "page":
        page = await lookup.block(_str(parent.get("pageId")))
        if (not page or page.get("space_id") != space["id"] or not page.get("alive")
                or not role_at_least(await effective_role(lookup, page["id"], uid), "read_and_write")):
            raise PermissionDenied("이 페이지에는 가져올 수 없습니다.")
        after = _str(parent.get("afterBlockId"))
        content = page.get("content") or []
        return page["id"], "block", (after if after in content else (content[-1] if content else None)), None
    sv = await space_view_of(ctx.db, uid, space["id"])
    if not sv:
        raise NotFoundError("워크스페이스 보기를 찾을 수 없습니다.")
    return space["id"], "space", None, sv


@rpc("importFiles")
async def import_files(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """올린 파일들을 개인 페이지(또는 고른 페이지 아래) 페이지·데이터베이스로 가져온다."""
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    space = await _member_space(lookup, _str(body.get("spaceId")), uid)
    raw = body.get("files")
    files = raw if isinstance(raw, list) else []
    if not files:
        raise ValidationError("가져올 파일이 없습니다.")
    if len(files) > MAX_FILES:
        raise ValidationError(f"한 번에 {MAX_FILES}개 파일까지 가져올 수 있습니다.")
    parent_id, parent_table, after, sv = await _import_target(ctx, lookup, uid, space, body.get("parent"))
    uploads = [await _upload(ctx, f, uid) for f in files]
    if sum(u["size"] for u in uploads) > MAX_REQUEST_BYTES:
        raise PayloadTooLargeError(REQUEST_TOO_LARGE)
    _rate_limit(uid, len(uploads))
    specs, images = await _run_parse(_parse_files, uploads, clean_types(body.get("csvTypes")))
    if images:
        replace_image_urls(specs, await _store_images(ctx, uid, space["id"], images))
    builder = OpsBuilder(space["id"], uid)
    roots: list[str] = []
    for s in specs:
        extra = ({"permissions": [{"type": "user_permission", "role": "editor", "user_id": uid, "added_timestamp": now_ms()}]}
                 if parent_table == "space" else {})
        roots.append(builder.block(s, parent_id, parent_table, extra))
    if builder.block_count > MAX_BLOCKS:
        raise PayloadTooLargeError(TOO_LARGE)
    spend_copy_budget(uid, builder.block_count)  # 쓰기 전에: 시간당 블록 예산
    ops = builder.ops
    if parent_table == "space":
        for rid in reversed(roots):
            ops.append({"pointer": {"table": "space_view", "id": sv["id"], "spaceId": space["id"]}, "path": ["private_pages"],
                        "command": "listBefore", "args": {"id": rid}})
    else:
        for rid in roots:
            ops.append({"pointer": {"table": "block", "id": parent_id, "spaceId": space["id"]}, "path": ["content"],
                        "command": "listAfter", "args": {"id": rid, "after": after} if after else {"id": rid}})
            after = rid
    try:
        changes = await apply_as_user(ctx, uid, space["id"], ops)
    except PayloadTooLargeError:
        raise PayloadTooLargeError(TOO_LARGE) from None
    pages, databases = count_pages(specs)
    return {"pageIds": roots, "pages": pages, "databases": databases, "recordMap": await record_map_of(ctx.db, uid, changes)}


# ---------------------------------------------------------------- CSV

def _csv_rows(upload: dict) -> list[list[str]]:
    if upload["ext"] not in ("csv", "tsv"):
        raise _UserError(ValidationError("CSV 또는 TSV 파일을 올려 주세요."))
    try:
        data = _read(upload["path"])
    except OSError:
        raise _UserError(NotFoundError(UPLOAD_NOT_FOUND.format(name=upload["name"]))) from None
    return parse_table(decode_text(data), upload["ext"])


async def _database(lookup: Lookup, block_id: str, uid: str) -> tuple[dict, dict]:
    """행을 더할 수 있는 데이터베이스 블록과 그 원본 컬렉션."""
    block = await lookup.block(block_id)
    role = await effective_role(lookup, block_id, uid) if block else "none"
    if not block or not block.get("alive") or role == "none":
        raise NotFoundError("데이터베이스를 찾을 수 없습니다.")
    if block.get("type") not in ("collection_view", "collection_view_page"):
        raise ValidationError("CSV 합치기는 데이터베이스에서만 할 수 있습니다.")
    col = await lookup.collection(_str(block.get("collection_id")))
    if not col or col.get("alive") is False or col.get("parent_id") != block["id"]:
        raise ValidationError("원본 데이터베이스에서 CSV를 합치세요.")
    if not role_at_least(role, "read_and_write"):
        raise PermissionDenied("행을 추가하려면 편집 권한이 필요합니다.")
    return block, col


async def _visible_schema(lookup: Lookup, col: dict, uid: str) -> dict:
    """이 사람에게 보이는 속성만(속성 권한으로 가린 것은 짝짓기에도 쓰지 않는다)."""
    red = await redact_database_record(lookup, "collection", col, uid)
    schema = red.get("schema") if isinstance(red, dict) else None
    return {k: v for k, v in (schema or {}).items() if isinstance(v, dict)}


def _col_name(col: dict) -> str:
    return "".join(d[0] for d in col.get("name") or [] if isinstance(d, list) and d and isinstance(d[0], str))


def _preview_columns(upload: dict) -> tuple[list[dict], int]:
    """스레드에서: CSV를 읽어 열마다 이름·추측한 형식·예시 값(열×행 형식 검사도 이벤트 루프 밖에서)."""
    rows = _csv_rows(upload)
    header = header_names(rows[0] if rows else [])
    data = rows[1:]
    columns = [{
        "index": i, "name": h,
        "type": "title" if i == 0 else infer_column_type(h, [r[i] if i < len(r) else "" for r in data]),
        "samples": [(r[i] if i < len(r) else "")[:80] for r in data[:3]],
    } for i, h in enumerate(header)]
    return columns, len(data)


@rpc("previewCsv")
async def preview_csv(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """CSV 가져오기 둘째 단계(열 짝짓기): 머리글·추측한 형식·예시 값. blockId가 있으면 합칠 데이터베이스의 속성."""
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    await _member_space(lookup, _str(body.get("spaceId")), uid)
    upload = await _upload(ctx, {"url": body.get("url"), "name": body.get("name")}, uid)
    if not limits.hit(f"preview:{uid}", PREVIEW_PER_MINUTE, 60_000):
        raise RateLimitedError(PREVIEW_LIMITED)
    columns, count = await _run_parse(_preview_columns, upload)
    out: dict[str, Any] = {"columns": columns, "rows": count, "types": CSV_COLUMN_TYPES}
    if body.get("blockId"):
        block, col = await _database(lookup, _str(body.get("blockId")), uid)
        schema = await _visible_schema(lookup, col, uid)
        out["target"] = {"blockId": block["id"], "name": _col_name(col), "properties": [
            {"id": pid, "name": p.get("name") or "", "type": p.get("type")} for pid, p in schema.items() if p.get("type") in MERGEABLE]}
    return out


@rpc("mergeCsv")
async def merge_csv(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """CSV 행을 기존 데이터베이스에 더한다(기존 행은 바꾸지 않는다). 짝이 없는 열은 새 텍스트 속성."""
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    block, col = await _database(lookup, _str(body.get("blockId")), uid)
    await _member_space(lookup, _str(block.get("space_id")), uid)
    upload = await _upload(ctx, {"url": body.get("url"), "name": body.get("name")}, uid)
    _rate_limit(uid, 1)
    rows = await _run_parse(_csv_rows, upload)
    if len(rows) < 2:
        raise ValidationError("CSV에 행이 없습니다.")
    mapping = body.get("mapping") if isinstance(body.get("mapping"), dict) else {}
    visible = await _visible_schema(lookup, col, uid)
    full = col.get("schema") if isinstance(col.get("schema"), dict) else {}
    by_name = {str(p.get("name") or "").strip().lower(): pid for pid, p in visible.items()}
    header = [h.strip() for h in rows[0]]
    targets: list[str | None] = []
    new_props: dict[str, dict] = {}
    for i, h in enumerate(header):
        m = mapping.get(str(i))
        m = m if isinstance(m, str) else None
        existing = by_name.get(h.lower())
        if m == "skip":
            targets.append(None)
        elif m and m != "new" and m in visible and visible[m].get("type") in MERGEABLE:
            targets.append(m)
        elif not m and i == 0 and not existing:
            targets.append("title")
        elif not m and existing and visible[existing].get("type") in MERGEABLE:
            targets.append(existing)
        elif not h:
            targets.append(None)
        else:
            pid = short_prop_id()
            while pid in full or pid in new_props:
                pid = short_prop_id()
            new_props[pid] = {"name": h[:200], "type": "text"}
            by_name[h.lower()] = pid
            targets.append(pid)
    schema = {**visible, **new_props}
    space_id = block.get("space_id")
    now = now_ms()
    row_ops: list[dict] = []
    added: dict[str, list[str]] = {}
    known_of = {pid: {o.get("value") for o in (schema[pid].get("options") or []) if isinstance(o, dict)}
                for pid in targets if pid and schema[pid].get("type") in ("select", "status", "multi_select")}
    for ri, r in enumerate(rows[1:]):
        if all(not c.strip() for c in r):
            continue
        props: dict[str, list] = {}
        for ci, pid in enumerate(targets):
            raw = (r[ci] if ci < len(r) else "").strip()
            if not pid or not raw:
                continue
            prop = schema[pid]
            kind = prop.get("type")
            v: Any = raw
            if kind == "date":
                d = parse_date_cell(raw)
                if not d:
                    continue
                v = {"date": d}
            elif kind == "multi_select":
                v = [x.strip() for x in raw.split(",") if x.strip()]
            if kind in ("select", "status", "multi_select"):
                known = known_of[pid]
                for val in (v if isinstance(v, list) else [v]):
                    val = val.replace(",", " ").strip()
                    if val and val not in known and val not in added.setdefault(pid, []) and len(added[pid]) < 200:
                        added[pid].append(val)
            enc = encode_row_value(prop, v)
            if enc:
                props[pid] = enc
        rid = new_id()
        row_ops.append({"pointer": {"table": "block", "id": rid, "spaceId": space_id}, "path": [], "command": "set", "args": {
            "id": rid, "type": "page", "properties": props, "parent_id": col["id"], "parent_table": "collection",
            "space_id": space_id, "alive": True, "created_time": now + ri, "created_by_id": uid, "created_by_table": "lit_user",
            "last_edited_time": now + ri, "last_edited_by_id": uid, "last_edited_by_table": "lit_user"}})
    ops: list[dict] = []
    ptr = {"table": "collection", "id": col["id"], "spaceId": space_id}
    for pid, prop in new_props.items():
        ops.append({"pointer": ptr, "path": ["schema", pid], "command": "set", "args": prop})
    for pid, vals in added.items():
        if not vals:
            continue
        prop = full.get(pid) or {}
        opts = [o for o in prop.get("options") or [] if isinstance(o, dict)]
        new_opts = [{"id": new_id(), "value": v, "color": COLORS[1 + (len(opts) + k) % (len(COLORS) - 1)]} for k, v in enumerate(vals)]
        ops.append({"pointer": ptr, "path": ["schema", pid, "options"], "command": "set", "args": opts + new_opts})
        groups = prop.get("groups")
        if prop.get("type") == "status" and isinstance(groups, list) and groups and isinstance(groups[0], dict):
            first = {**groups[0], "optionIds": [*(groups[0].get("optionIds") or []), *(o["id"] for o in new_opts)]}
            ops.append({"pointer": ptr, "path": ["schema", pid, "groups"], "command": "set", "args": [first, *groups[1:]]})
    ops.extend(row_ops)
    # 새 속성은 모든 표 보기에 보이게
    if new_props:
        for vid in block.get("view_ids") or []:
            view = await lookup.get("collection_view", vid) if isinstance(vid, str) else None
            if not view or view.get("type") != "table":
                continue
            current = [p for p in (view.get("format") or {}).get("table_properties") or [] if isinstance(p, dict)]
            ops.append({"pointer": {"table": "collection_view", "id": vid, "spaceId": space_id}, "path": ["format", "table_properties"],
                        "command": "set", "args": current + [{"property": p, "visible": True, "width": 200} for p in new_props]})
    spend_copy_budget(uid, len(row_ops))
    try:
        changes = await apply_as_user(ctx, uid, space_id, ops)
    except PayloadTooLargeError:
        raise PayloadTooLargeError(CSV_TOO_LARGE) from None
    return {"added": len(row_ops), "newProperties": [p["name"] for p in new_props.values()],
            "recordMap": await record_map_of(ctx.db, uid, changes)}
