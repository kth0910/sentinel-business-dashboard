"""링크 미리보기 RPC(원본 api/modules/blocks.ts getLinkMetadata·saveBookmarkPreview·resolveEmbedLink).

서버가 사용자가 준 외부 주소를 가져오므로 가져오기는 모두 `safe_fetch`(SSRF 방어)로만 하고, 서버를 외부 스캐너로 쓰지
못하게 사람마다 1분에 60번 상한을 둔다(프로세스 메모리, 워커 1개 전제). 설정 `link_preview_enabled`가 거짓이면 아무것도
가져오지 않는다(북마크는 주소만, 임베드는 YouTube·Vimeo·Loom 주소 변환만). 사설·내부 주소는 미리보기하지 않는다.
가져오기 실패는 오류가 아니라 "미리보기 없음"이다.
"""
import asyncio
import json
import logging
import time
import urllib.parse
from collections import deque
from dataclasses import asdict, fields, replace
from typing import Any

from app.config import get_settings
from app.databases.common import apply_as_user, record_map_of, require_user
from app.files.rules import file_ids_in
from app.links.meta import (
    MAX_OEMBED_HTML_CHARS,
    PageMeta,
    decode_body,
    iframe_src,
    is_http_url,
    parse_meta,
    video_embed,
)
from app.links.safefetch import safe_fetch
from app.records.permissions import Lookup, effective_role, role_at_least
from app.records.store import now_ms
from app.rpc.errors import NotFoundError, PermissionDenied, RateLimitedError, ValidationError
from app.rpc.registry import RpcContext, rpc

logger = logging.getLogger(__name__)

PREVIEW_PER_MINUTE = 60
_WINDOW_SECONDS = 60.0
MAX_EMBED_WIDTH = 708
MIN_EMBED_HEIGHT = 120
MAX_EMBED_HEIGHT = 1200
DEFAULT_EMBED_HEIGHT = 400

BAD_URL = "올바른 주소가 아닙니다."
TOO_OFTEN = "링크 미리보기를 너무 자주 요청했습니다. 1분 뒤 다시 시도하세요."
NO_BLOCK = "블록을 찾을 수 없습니다."
NO_EDIT = "이 페이지를 편집할 권한이 없습니다."
NOT_BOOKMARK = "북마크 블록에만 미리보기를 저장할 수 있습니다."

# 사람(계정 ID)마다 최근 1분 안의 미리보기 시각들
_hits: dict[str, deque[float]] = {}


def preview_budget(user_id: str) -> None:
    """미리보기 가져오기 한 번을 센다. 최근 1분에 60번을 넘으면 RateLimitedError."""
    now = time.monotonic()
    for uid in [u for u, q in _hits.items() if not q or now - q[-1] >= _WINDOW_SECONDS]:
        del _hits[uid]  # 1분 넘게 쓰지 않은 사람은 지워 기록이 쌓이지 않게 한다
    q = _hits.setdefault(user_id, deque())
    while q and now - q[0] >= _WINDOW_SECONDS:
        q.popleft()
    if len(q) >= PREVIEW_PER_MINUTE:
        raise RateLimitedError(TOO_OFTEN)
    q.append(now)


def reset_budget() -> None:
    """테스트용: 횟수 기록을 비운다."""
    _hits.clear()


def _enabled() -> bool:
    return get_settings().link_preview_enabled


async def _release_db(ctx: RpcContext) -> None:
    """외부 주소를 기다리는 동안(최대 수 초) DB 연결을 트랜잭션 안에 붙잡아 두지 않도록 읽기 트랜잭션을 끝낸다."""
    await ctx.db.commit()


async def _fetch(url: str, accept: str | None = None):
    """safe_fetch 결과(2xx만). 막힌 주소·네트워크 오류·시간 초과는 None(미리보기 없음)."""
    try:
        res = await (safe_fetch(url, accept=accept) if accept else safe_fetch(url))
    except Exception as e:  # noqa: BLE001  (미리보기는 최선 노력: 어떤 실패도 "미리보기 없음"으로)
        logger.info("링크 미리보기 가져오기 실패: %s", type(e).__name__)
        return None
    return res if 200 <= res.status < 300 else None


async def _page_meta(url: str) -> PageMeta | None:
    """주소의 HTML을 가져와 메타를 읽는다. HTML이 아니면 None. (상한 검사·켜짐 확인은 부르는 쪽에서)"""
    res = await _fetch(url)
    if res is None:
        return None
    ctype = res.content_type.split(";", 1)[0].strip().lower()
    if ctype and ctype not in ("text/html", "application/xhtml+xml"):
        return None
    # 최대 1MB를 풀고 읽는 일은 이벤트 루프 밖에서 한다(워커가 하나라 루프가 막히면 서버 전체가 멈춘다)
    return await asyncio.to_thread(_parse_page, res.body, res.content_type, res.url)


def _parse_page(body: bytes, content_type: str, url: str) -> PageMeta:
    return parse_meta(decode_body(body, content_type), url)


def _parse_json(body: bytes, content_type: str) -> Any:
    try:
        return json.loads(decode_body(body, content_type))
    except ValueError:
        return None


def _provider(url: str) -> str:
    return (urllib.parse.urlsplit(url).hostname or "").removeprefix("www.")


@rpc("getLinkMetadata")
async def get_link_metadata(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    url = body.get("url")
    if not is_http_url(url):
        raise ValidationError(BAD_URL)
    out: dict[str, Any] = {"url": url, "title": None, "description": None, "icon_url": None, "provider": _provider(url)}
    if _enabled():
        preview_budget(uid)
        await _release_db(ctx)
        meta = await _page_meta(url)
        if meta is not None:
            out.update(title=meta.title, description=meta.description, icon_url=meta.icon)
    return out


async def _editable_block(ctx: RpcContext, block_id: Any, uid: str) -> dict:
    lookup = Lookup(ctx.db)
    b = await lookup.block(block_id) if isinstance(block_id, str) else None
    if not b or not b.get("alive"):
        raise NotFoundError(NO_BLOCK)
    if not role_at_least(await effective_role(lookup, b["id"], uid), "read_and_write"):
        raise PermissionDenied(NO_EDIT)
    return b


def _op(b: dict, path: list[str], command: str, args: Any) -> dict:
    return {"pointer": {"table": "block", "id": b["id"], "spaceId": b.get("space_id")}, "path": path,
            "command": command, "args": args}


@rpc("saveBookmarkPreview")
async def save_bookmark_preview(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    blk = body.get("block") if isinstance(body.get("block"), dict) else {}
    url = body.get("url")
    first = await _editable_block(ctx, blk.get("id"), uid)
    if first.get("type") != "bookmark":
        # 미리보기 제목·설명을 북마크가 아닌 블록(페이지 제목 등)에 덮어쓰지 않게 한다
        raise ValidationError(NOT_BOOKMARK)
    if not is_http_url(url):
        raise ValidationError(BAD_URL)
    meta = None
    if _enabled():
        preview_budget(uid)
        await _release_db(ctx)
        meta = _without_file_urls(await _page_meta(url))
    # 가져오는 동안 지워졌거나 권한이 바뀌었을 수 있어 다시 본다(쓰기 자체도 guard가 다시 검사한다)
    b = await _editable_block(ctx, blk.get("id"), uid)
    if b.get("type") != "bookmark":
        raise ValidationError(NOT_BOOKMARK)
    ops: list[dict] = []
    if meta is not None:
        if meta.title:
            ops.append(_op(b, ["properties", "title"], "set", [[meta.title]]))
        if meta.description:
            ops.append(_op(b, ["properties", "description"], "set", [[meta.description]]))
        fmt = {}
        if is_http_url(meta.icon):
            fmt["bookmark_icon"] = meta.icon
        if is_http_url(meta.image):
            fmt["bookmark_cover"] = meta.image
        if fmt:
            ops.append(_op(b, ["format"], "update", fmt))
    ops.append(_op(b, ["last_edited_time"], "set", now_ms()))
    changes = await apply_as_user(ctx, uid, b.get("space_id"), ops)
    metadata = {k: v for k, v in asdict(meta).items() if v} if meta is not None else {}
    return {"recordMap": await record_map_of(ctx.db, uid, changes), "url": url, "metadata": metadata}


def _without_file_urls(meta: PageMeta | None) -> PageMeta | None:
    """외부 페이지 메타 값 중 이 서버의 `/files/<id>` 주소가 든 것을 버린다. 남의 파일일 수 있어 저장하면
    applyChanges의 새 참조 검사가 미리보기 전체를 403으로 막고, 읽을 수 있는 파일이어도 외부 페이지가 정한 참조를
    만들 이유가 없다."""
    if meta is None:
        return None
    return replace(meta, **{f.name: None for f in fields(meta) if file_ids_in(getattr(meta, f.name))})


def _empty_embed() -> dict[str, Any]:
    return {"type": "embed", "empty": True, "format": {}, "properties": {}}


def _int(v: Any) -> int | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)) and v == v and abs(v) < 1e9:
        return int(v)
    if isinstance(v, str) and v.strip().isdigit():
        return int(v.strip())
    return None


async def _oembed(page_url: str) -> dict | None:
    """페이지 HTML의 oEmbed 링크를 따라가 JSON을 읽는다. 없거나 잘못되면 None."""
    meta = await _page_meta(page_url)
    if meta is None or not meta.oembed:
        return None
    res = await _fetch(meta.oembed, accept="application/json,text/javascript;q=0.9,*/*;q=0.1")
    if res is None:
        return None
    data = await asyncio.to_thread(_parse_json, res.body, res.content_type)
    return data if isinstance(data, dict) else None


@rpc("resolveEmbedLink")
async def resolve_embed_link(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    source = body.get("source")
    if not is_http_url(source):
        return _empty_embed()
    page_width = _int(body.get("pageWidth"))
    width = min(page_width if page_width and page_width > 0 else MAX_EMBED_WIDTH, MAX_EMBED_WIDTH)
    video = video_embed(source)
    if video:
        return {
            "type": "video", "empty": False,
            "format": {"display_source": video, "block_width": width, "block_height": round(width * 9 / 16),
                       "block_preserve_scale": True},
            "properties": {"source": [[source]]},
        }
    if not _enabled():
        return _empty_embed()
    # 페이지 HTML과 그 안의 oEmbed JSON, 두 번 가져오지만 상한에는 한 번으로 센다(원본과 같음). 두 번 모두 safe_fetch라
    # 각각 6초·1MB 상한과 주소 검사를 받는다
    preview_budget(uid)
    await _release_db(ctx)
    data = await _oembed(source)
    if data is None:
        return _empty_embed()
    if data.get("type") == "photo" and is_http_url(data.get("url")):
        photo_width = _int(data.get("width"))
        return {
            "type": "image", "empty": False,
            "format": {"display_source": data["url"],
                       "block_width": min(photo_width, width) if photo_width and photo_width > 0 else width,
                       "block_preserve_scale": True},
            "properties": {"source": [[data["url"]]]},
        }
    raw_html = data.get("html")
    # oEmbed html은 앞 16KB만 보고(iframe_src 안에서도 자름) 루프 밖에서 읽는다
    src = await asyncio.to_thread(iframe_src, raw_html[:MAX_OEMBED_HTML_CHARS] if isinstance(raw_html, str) else None)
    if not src:
        return _empty_embed()
    height = _int(data.get("height")) or DEFAULT_EMBED_HEIGHT
    return {
        "type": "embed", "empty": False,
        "format": {"display_source": src, "block_width": width,
                   "block_height": max(MIN_EMBED_HEIGHT, min(height, MAX_EMBED_HEIGHT))},
        "properties": {"source": [[source]]},
    }
