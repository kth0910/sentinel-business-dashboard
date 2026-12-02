"""내보내기 RPC: 원본 api/modules/export.ts의 startPageExport·exportWorkspace와 export_expire 작업.

- Markdown & CSV, HTML만 서버가 만든다. 페이지 PDF는 501로 답해 화면이 자기 인쇄 내보내기(exportPage.ts의
  exportLocally)로 넘어가게 하고, 워크스페이스 PDF는 원본처럼 Business 이상 기능이라 403.
- 내보낼 내용은 내보내는 사람이 지금 읽을 수 있는 것만(snapshot.py: 화면이 받는 레코드 맵과 같은 권한·속성 가리기).
- 결과 파일은 `private`(만든 사람만 내려받음)로 저장하고 7일 뒤 `export_expire` 작업이 지운다. 워크스페이스 내보내기와
  큰 페이지 내보내기는 받은 편지함에 `export_completed` 알림(내려받기 단추)도 남긴다.
- 정책: 워크스페이스·팀스페이스의 "내보내기 끄기"(소유자·멤버 관리자는 예외), 게스트는 전체 권한 페이지만.
- 렌더링과 ZIP 쓰기는 스레드에서(동시 2개, limits.run_heavy).
`getJobStatus`는 만들지 않는다: 이 서버는 결과를 바로 돌려주고 taskId를 쓰지 않는다.
"""
import asyncio
import re
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.databases.common import require_user
from app.files.rules import file_id_from_url
from app.files.store import delete_file, store_bytes, store_stream, upload_root
from app.notifications.notify import push_notification
from app.notifications.scheduler import cancel_job, register_job_handler, schedule_job
from app.records.permissions import Lookup, effective_role, is_space_admin, is_space_member, role_at_least
from app.records.seed import space_view_of
from app.records.serverwrite import ServerWrite
from app.records.store import new_id, now_ms
from app.rpc.errors import NotFoundError, PayloadTooLargeError, PermissionDenied, RateLimitedError, RpcError, ValidationError
from app.rpc.registry import RpcContext, rpc
from app.sharing.policy import team_of_block
from app.transfer import limits
from app.transfer.render import Options, export_tree, flatten_paths, safe_name
from app.transfer.snapshot import SnapshotTooLarge, collect
from app.transfer.ziputil import write_zip

EXPORTS_PER_MINUTE = 30
LINK_DAYS = 7
LARGE_EXPORT_BYTES = 50 * 1024 * 1024
LARGE_EXPORT_FILES = 2000
MAX_OUTPUT_BYTES = 2 * 1024 * 1024 * 1024
CHUNK = 64 * 1024
TOO_LARGE = "내보낼 내용이 너무 큽니다. 하위 페이지를 나누어 내보내세요."
NOTHING = "내보낼 내용이 없습니다."
RATE_LIMITED = f"이 워크스페이스에서는 1분에 {EXPORTS_PER_MINUTE}번까지 내보낼 수 있습니다. 잠시 뒤에 다시 시도해 주세요."
DEFERRED = "내보낼 내용이 커서 준비되면 받은 편지함으로 내려받기 링크를 보내 드립니다."


class NotImplementedRpc(RpcError):
    """501: 화면이 자기 내보내기로 넘어가는 신호(exportPage.ts)."""

    status = 501
    name = "NotImplemented"


def _str(v: Any) -> str:
    return v if isinstance(v, str) else ""


def _format(v: Any) -> str:
    s = _str(v).lower()
    return s if s in ("html", "pdf") else "markdown"


def _clean_views(v: Any) -> dict[str, str]:
    out: dict[str, str] = {}
    if not isinstance(v, dict):
        return out
    for k, vid in list(v.items())[:500]:
        if isinstance(k, str) and isinstance(vid, str) and re.fullmatch(r"[\w-]{1,64}", k) and re.fullmatch(r"[\w-]{1,64}", vid):
            out[k] = vid
    return out


def _time_zone(v: Any) -> str | None:
    if not isinstance(v, str) or len(v) > 64 or not re.fullmatch(r"[A-Za-z0-9_+\-/]+", v):
        return None
    try:
        from zoneinfo import ZoneInfo

        ZoneInfo(v)
        return v
    except Exception:
        return None


def _export_problem(space: dict | None, team: dict | None, user_id: str) -> str | None:
    """원본 policyProblem('export'): 팀 settings.disable_export 참 = 더 엄격, 거짓 = 워크스페이스 금지의 명시적 예외."""
    if is_space_admin(space, user_id):
        return None
    flag = ((team or {}).get("settings") or {}).get("disable_export") if isinstance((team or {}).get("settings"), dict) else None
    if flag is True:
        return "이 팀스페이스에서는 내보내기가 꺼져 있습니다."
    if (space or {}).get("disable_export") and flag is not False:
        return "이 워크스페이스에서는 내보내기가 꺼져 있습니다."
    return None


def _rate_limit(space_id: str, uid: str) -> None:
    if not limits.hit(f"export:user:{uid}", EXPORTS_PER_MINUTE, 60_000) or not limits.hit(
            f"export:space:{space_id}", EXPORTS_PER_MINUTE * 3, 60_000):
        raise RateLimitedError(RATE_LIMITED)


async def _file_chunks(path: Path) -> AsyncIterator[bytes]:
    f = await asyncio.to_thread(open, path, "rb")
    try:
        while True:
            chunk = await asyncio.to_thread(f.read, CHUNK * 16)
            if not chunk:
                break
            yield chunk
    finally:
        await asyncio.to_thread(f.close)


def _render(snap, root_ids: list[tuple[str, str]], opts: Options, flatten: bool) -> list[tuple[str, bytes | Path]]:
    """스레드에서: (디렉터리 접두어, 뿌리 ID)마다 내보낸 파일을 모은다."""
    files: list[tuple[str, bytes | Path]] = []
    for prefix, rid in root_ids:
        got = export_tree(snap, rid, opts)
        if got:
            files.extend((prefix + p, d) for p, d in got[0])
    return flatten_paths(files) if flatten else files


def _zip_to_temp(files: list[tuple[str, bytes | Path]]) -> tuple[Path, int]:
    tmp_dir = upload_root() / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    target = tmp_dir / f"export-{new_id()}.zip.part"
    try:
        size = write_zip(target, files)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return target, size


async def _pack(ctx: RpcContext, uid: str, space_id: str, files: list[tuple[str, bytes | Path]], base: str, force_zip: bool):
    """파일 하나면 그대로, 아니면 ZIP으로 저장(비공개)."""
    if len(files) == 1 and not force_zip:
        path, data = files[0]
        raw = data if isinstance(data, bytes) else await asyncio.to_thread(Path(data).read_bytes)
        return await store_bytes(ctx.db, path.split("/")[-1], raw, uid, space_id, private=True)
    target, size = await limits.run_heavy(_zip_to_temp, files)
    try:
        if size > MAX_OUTPUT_BYTES:
            raise PayloadTooLargeError(TOO_LARGE)
        return await store_stream(ctx.db, _file_chunks(target), name=f"{base}.zip", claimed_mime="application/zip",
                                  user_id=uid, space_id=space_id, max_bytes=MAX_OUTPUT_BYTES, private=True)
    finally:
        target.unlink(missing_ok=True)


async def _finish(ctx: RpcContext, uid: str, space_id: str, stored, *, kind: str, page_id: str | None, notify: bool) -> int:
    """7일 뒤 지우기를 예약하고(필요하면) 받은 편지함 알림을 남긴다. 만료 시각을 돌려준다."""
    expires = now_ms() + LINK_DAYS * 86_400_000
    fid = file_id_from_url(stored.url)
    try:
        async with ServerWrite(ctx.db) as w:
            if fid:
                await cancel_job(ctx.db, f"export-expire:{fid}")
                await schedule_job(ctx.db, "export_expire", f"export-expire:{fid}", expires, {"fileId": fid})
            if notify:
                await push_notification(w, user_id=uid, space_id=space_id, type="export_completed", navigable_block_id=page_id,
                                        activity={"kind": kind, "url": stored.url, "filename": stored.name, "size": stored.size,
                                                  "expires": expires})
    except BaseException:
        # 만료 예약이 없으면 결과 파일이 영영 남는다: 저장한 결과를 지우고 오류를 그대로 낸다
        if fid:
            try:
                await ctx.db.rollback()
                await delete_file(ctx.db, fid)
            except Exception:  # noqa: BLE001 - 원래 오류를 가리지 않는다
                pass
        raise
    return expires


async def _expire(db, payload: Any, job) -> None:
    fid = payload.get("fileId") if isinstance(payload, dict) else None
    if isinstance(fid, str):
        await delete_file(db, fid)


register_job_handler("export_expire", _expire)


@rpc("startPageExport")
async def start_page_export(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    opts = body.get("exportOptions") if isinstance(body.get("exportOptions"), dict) else {}
    block_ref = body.get("block") if isinstance(body.get("block"), dict) else {}
    block_id = _str(body.get("blockId")) or _str(block_ref.get("id"))
    block = await lookup.block(block_id) if block_id else None
    role = await effective_role(lookup, block_id, uid) if block else "none"
    if not block or not block.get("alive") or not role_at_least(role, "reader"):
        raise NotFoundError("페이지를 찾을 수 없습니다.")
    space = await lookup.space(block.get("space_id"))
    problem = _export_problem(space, await team_of_block(lookup.get, block["id"]), uid)
    if problem:
        raise PermissionDenied(problem)
    if not is_space_member(space, uid) and role != "editor":
        raise PermissionDenied("게스트는 전체 권한이 있는 페이지만 내보낼 수 있습니다.")
    fmt = _format(body.get("format", opts.get("exportType")))
    if fmt == "pdf":
        raise NotImplementedRpc("PDF는 화면에서 인쇄로 내보냅니다.")
    _rate_limit(block["space_id"], uid)
    include_subpages = bool(body.get("includeSubpages", body.get("recursive")))
    contents = opts.get("includeContents")
    include_files = bool(body.get("includeFiles", contents != "no_files" if contents else False))
    flatten = bool(body.get("flatten", opts.get("flattenExportFiletree")))
    view_kind = body.get("databaseView", opts.get("collectionViewExportType"))
    options = Options(
        format=fmt, include_subpages=include_subpages, include_files=include_files,
        include_comments=fmt == "html" and bool(body.get("includeComments", opts.get("includeComments"))),
        database_view="default" if view_kind in ("all", "default", "defaultView") else "current",
        current_views=_clean_views(body.get("currentViews", opts.get("currentViews"))),
        time_zone=_time_zone(body.get("timeZone", opts.get("timeZone"))),
    )
    try:
        snap = await collect(lookup, uid, [block["id"]], include_subpages=include_subpages, include_files=include_files)
    except SnapshotTooLarge:
        raise PayloadTooLargeError(TOO_LARGE) from None
    files = await limits.run_heavy(_render, snap, [("", block["id"])], options, flatten)
    if not files:
        raise ValidationError(NOTHING)
    title = snap.block(block["id"])
    base = safe_name(_title_of(snap, title))
    stored = await _pack(ctx, uid, block["space_id"], files, base, include_files and len(files) > 1)
    pages = sum(1 for p, _ in files if re.search(r"\.(md|html|csv)$", p))
    large = stored.size > LARGE_EXPORT_BYTES or len(files) > LARGE_EXPORT_FILES
    await _finish(ctx, uid, block["space_id"], stored, kind="page", page_id=block["id"], notify=large)
    if large:
        return {"deferred": True, "message": DEFERRED, "pages": pages, "files": len(files)}
    return {"url": stored.url, "exportURL": stored.url, "filename": stored.name, "fileName": stored.name,
            "pages": pages, "files": len(files)}


def _title_of(snap, b: dict | None) -> str:
    from app.transfer.render import Renderer

    return Renderer(snap, Options()).title(b)


# 사용자 결정(2026-12-03): 워크스페이스 전체 내보내기는 화면에서 숨기고 아무도 못 하게 한다(페이지별 내보내기는 그대로).
# 경로는 남겨 두고 테스트는 이 값을 켜서 돌린다.
WORKSPACE_EXPORT_ENABLED = False
WORKSPACE_EXPORT_DISABLED = "워크스페이스 전체 내보내기는 사용할 수 없습니다. 페이지별로 내보내세요."


@rpc("exportWorkspace")
async def export_workspace(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    if not WORKSPACE_EXPORT_ENABLED:
        raise PermissionDenied(WORKSPACE_EXPORT_DISABLED)
    lookup = Lookup(ctx.db)
    space = await lookup.space(_str(body.get("spaceId")))
    if not space or not is_space_member(space, uid):
        raise PermissionDenied("이 워크스페이스의 멤버가 아닙니다.")
    problem = _export_problem(space, None, uid)
    if problem:
        raise PermissionDenied(problem)
    fmt = _format(body.get("format"))
    if fmt == "pdf":
        raise PermissionDenied("워크스페이스 전체를 PDF로 내보내기는 Business 요금제 기능입니다. HTML이나 Markdown으로 내보내세요.")
    _rate_limit(space["id"], uid)
    sv = await space_view_of(ctx.db, uid, space["id"])
    groups: list[tuple[str, list[str]]] = [("Private/", list((sv or {}).get("private_pages") or [])),
                                           ("Workspace/", list(space.get("pages") or []))]
    for tid in (sv or {}).get("joined_teams") or []:
        team = await lookup.team(tid) if isinstance(tid, str) else None
        if team and team.get("alive") is not False and team.get("space_id") == space["id"]:
            # 팀스페이스마다 정책(팀의 내보내기 끄기)을 따로 본다
            if _export_problem(space, team, uid):
                continue
            groups.append((f"Teamspaces/{safe_name(str(team.get('name') or ''))}/", list(team.get("team_pages") or [])))
    roots: list[tuple[str, str]] = []
    for prefix, ids in groups:
        for bid in ids:
            if not isinstance(bid, str):
                continue
            b = await lookup.block(bid)
            if b and b.get("alive") and b.get("space_id") == space["id"] and role_at_least(await effective_role(lookup, bid, uid), "reader"):
                roots.append((prefix, bid))
    if not roots:
        raise ValidationError(NOTHING)
    options = Options(format=fmt, include_subpages=True, include_files=True, database_view="default")
    try:
        snap = await collect(lookup, uid, [r for _, r in roots], include_subpages=True, include_files=True)
    except SnapshotTooLarge:
        raise PayloadTooLargeError("워크스페이스가 너무 커서 한 번에 내보낼 수 없습니다. 페이지별로 나누어 내보내세요.") from None
    files = await limits.run_heavy(_render_workspace, snap, roots, options)
    if not files:
        raise ValidationError(NOTHING)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    stored = await _pack(ctx, uid, space["id"], files, f"Export-{safe_name(str(space.get('name') or ''))}-{stamp}", True)
    await _finish(ctx, uid, space["id"], stored, kind="workspace", page_id=None, notify=True)
    return {"url": stored.url, "exportURL": stored.url, "filename": stored.name, "fileName": stored.name}


def _render_workspace(snap, roots: list[tuple[str, str]], options: Options) -> list[tuple[str, bytes | Path]]:
    """같은 페이지가 두 묶음에 있으면(공유 페이지 등) 처음 것만. 파일 경로가 겹치면 뒤의 것을 버린다."""
    seen_ids: set[str] = set()
    out: list[tuple[str, bytes | Path]] = []
    paths: set[str] = set()
    for prefix, rid in roots:
        if rid in seen_ids:
            continue
        seen_ids.add(rid)
        got = export_tree(snap, rid, options)
        for p, d in (got[0] if got else []):
            if prefix + p not in paths:
                paths.add(prefix + p)
                out.append((prefix + p, d))
    return out

