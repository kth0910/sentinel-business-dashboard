"""사용자 정의 이모지 RPC(원본 api/modules/workspace.ts addCustomEmoji·editCustomEmoji·removeCustomEmoji).

이모지는 `space.settings.custom_emojis = [{id, name, url, created_by_id, created_time}]`(새 것이 맨 앞)에 있고,
이 키는 guard의 SERVER_SPACE_SETTINGS라 클라이언트 연산으로는 못 바꾼다. 서버가 `ServerWrite`로 저장하면
`put_record`가 주소의 파일 참조(file_refs, space 레코드)를 같은 트랜잭션에 쌓으므로 이모지 파일은 그 워크스페이스
멤버가 받는다. 그래서 주소는 부르는 사람이 지금 읽을 수 있는 `/files/` 파일이거나 http(s)만 받는다(원본은 `data:image/`도
받지만 레코드가 커져 받지 않는다). 남의 파일 주소를 붙여 넣어 접근을 얻는 길을 막는다.
"""
import re
from typing import Any

from app.files.access import can_read_file
from app.files.rules import file_ids_in
from app.members.common import load_space, require_user
from app.records.permissions import Lookup, is_space_admin, is_space_member
from app.records.serverwrite import ServerWrite
from app.records.store import new_id, now_ms
from app.rpc.errors import NotFoundError, PermissionDenied, ValidationError
from app.rpc.registry import RpcContext, rpc

# 원본 서버 상수는 이 PC에서 확인할 수 없어 화면(CustomEmojiUpload.tsx·settings/sections/emoji.tsx의 NAME_RE, "50자 미만")과 맞춘다.
EMOJI_NAME_RE = re.compile(r"^[a-z0-9_-]{1,49}$")
MAX_CUSTOM_EMOJIS = 1000
MAX_URL_LENGTH = 2048

# 올린 파일 주소 `/files/<id>` 또는 `/files/<id>/<이름>`(이름에는 경로 구분자·쿼리·조각·공백이 없음)
_FILE_PATH_RE = re.compile(
    r"/files/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(/[^/\\?#\s]*)?", re.I
)
_WEB_RE = re.compile(r"https?://\S+", re.I)
_CONTROL_RE = re.compile(r"[\x00-\x20\x7f]")

NOT_MEMBER = "워크스페이스 멤버가 아닙니다."
BAD_NAME = "이모지 이름에는 영문 소문자, 숫자, -, _만 쓸 수 있습니다."
NEED_IMAGE = "이미지를 먼저 올려 주세요."
NOT_FOUND = "이모지를 찾을 수 없습니다."


async def emoji_url_ok(lookup: Lookup, url: Any, user_id: str) -> bool:
    """이모지 주소로 쓸 수 있는지: 2,048자 이하이고, `/files/<id>…`면 부르는 사람이 그 파일을 지금 읽을 수 있어야 하고,
    아니면 `http://`·`https://`여야 한다(`data:`, `javascript:`, `//호스트` 등은 거짓).

    http(s) 주소 안에 `/files/<id>`가 들어 있어도 참조가 생기므로(`file_ids_in`은 문자열 어디서든 뽑는다) 그 파일도
    읽을 수 있어야 한다."""
    if not isinstance(url, str) or not url or len(url) > MAX_URL_LENGTH or _CONTROL_RE.search(url):
        return False
    if url.startswith("/"):
        if not _FILE_PATH_RE.fullmatch(url) or url.rsplit("/", 1)[-1] in (".", ".."):
            return False
    elif not _WEB_RE.fullmatch(url):
        return False
    for file_id in sorted(file_ids_in(url)):
        if not await can_read_file(lookup, file_id, user_id):
            return False
    return True


def clean_name(name: Any) -> str:
    """화면과 같이 앞뒤 공백을 지우고 소문자로, 이어진 공백은 `-` 하나로. 규칙에 맞지 않으면 ValidationError."""
    n = re.sub(r"\s+", "-", name.strip().lower()) if isinstance(name, str) else ""
    if not EMOJI_NAME_RE.fullmatch(n):
        raise ValidationError(BAD_NAME)
    return n


def emojis_of(space: dict) -> list[dict]:
    settings = space.get("settings")
    raw = settings.get("custom_emojis") if isinstance(settings, dict) else None
    return [e for e in raw if isinstance(e, dict)] if isinstance(raw, list) else []


async def _save_emojis(w: ServerWrite, space: dict, emojis: list[dict]) -> None:
    settings = space.get("settings")
    settings = {**(settings if isinstance(settings, dict) else {}), "custom_emojis": emojis}
    await w.save("space", {**space, "settings": settings})


async def _member_space(w: ServerWrite, space_id: Any, uid: str) -> dict:
    space = await load_space(w.db, space_id)
    if not is_space_member(space, uid):
        raise PermissionDenied(NOT_MEMBER)
    return space


def _find(emojis: list[dict], emoji_id: Any) -> dict:
    for e in emojis:
        if isinstance(emoji_id, str) and e.get("id") == emoji_id:
            return e
    raise NotFoundError(NOT_FOUND)


@rpc("addCustomEmoji")
async def add_custom_emoji(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    async with ServerWrite(ctx.db) as w:
        # 잠근 뒤에 읽어서 동시에 추가해도 서로 덮어쓰지 않는다
        space = await _member_space(w, body.get("spaceId"), uid)
        settings = space.get("settings") if isinstance(space.get("settings"), dict) else {}
        if settings.get("emoji_admin_only") and not is_space_admin(space, uid):
            raise PermissionDenied("워크스페이스 소유자만 이모지를 추가할 수 있습니다.")
        name = clean_name(body.get("name"))
        current = emojis_of(space)
        if any(e.get("name") == name for e in current):
            raise ValidationError(f"“{name}” 이모지가 이미 있습니다.")
        url = body.get("url")
        if not await emoji_url_ok(Lookup(w.db), url, uid):
            raise ValidationError(NEED_IMAGE)
        if len(current) >= MAX_CUSTOM_EMOJIS:
            raise ValidationError("이모지는 1,000개까지 추가할 수 있습니다.")
        emoji = {"id": new_id(), "name": name, "url": url, "created_by_id": uid, "created_time": now_ms()}
        await _save_emojis(w, space, [emoji, *current])
    return {"emoji": emoji, "recordMap": await w.record_map(uid)}


@rpc("editCustomEmoji")
async def edit_custom_emoji(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    async with ServerWrite(ctx.db) as w:
        space = await _member_space(w, body.get("spaceId"), uid)
        current = emojis_of(space)
        emoji = _find(current, body.get("emojiId"))
        if emoji.get("created_by_id") != uid and not is_space_admin(space, uid):
            raise PermissionDenied("이 이모지를 바꿀 수 없습니다.")
        name = clean_name(body.get("name"))
        if any(e.get("name") == name and e is not emoji for e in current):
            raise ValidationError("이미 쓰는 이름입니다.")
        url = body.get("url")
        # 주소가 그대로면 파일 권한은 다시 보지 않는다(이미 공간 참조가 있어 새 접근이 생기지 않음). 이름만 바꾸는
        # 호출이 예전에 저장된 주소(data: 등) 때문에 막히지 않게 한다
        if url != emoji.get("url") and not await emoji_url_ok(Lookup(w.db), url, uid):
            raise ValidationError(NEED_IMAGE)
        updated = [{**e, "name": name, "url": url} if e is emoji else e for e in current]
        await _save_emojis(w, space, updated)
    return {"recordMap": await w.record_map(uid)}


@rpc("removeCustomEmoji")
async def remove_custom_emoji(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    async with ServerWrite(ctx.db) as w:
        space = await _member_space(w, body.get("spaceId"), uid)
        current = emojis_of(space)
        emoji = _find(current, body.get("emojiId"))
        if emoji.get("created_by_id") != uid and not is_space_admin(space, uid):
            raise PermissionDenied("이모지를 추가한 사람이나 워크스페이스 소유자만 지울 수 있습니다.")
        await _save_emojis(w, space, [e for e in current if e is not emoji])
    return {"recordMap": await w.record_map(uid)}
