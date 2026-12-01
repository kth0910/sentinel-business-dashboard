"""업로드·내려받기 경로(원본 apps/server/src/app.ts의 `POST /api/upload`, `GET /files/:id/:name`).

화면 lib/api.ts uploadFile이 `POST /api/upload?name=&type=&spaceId=&blockId=`로 파일 바이트를 본문 그대로(multipart
아님) 보내고 `{url, id, name, size, mime}`를 받는다. 오류 본문은 RPC와 같은 `{errorId, name, message}`.
내려받기는 원본과 달리 로그인과 그 파일을 읽을 권한(app.files.access)이 필요하고, 거절은 모두 글자 404다.
"""
import logging
import re
import shutil
import uuid
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import ClientDisconnect

from app.auth.sessions import user_for_token
from app.config import get_settings
from app.db import get_db
from app.files.access import can_read_file
from app.files.rules import file_headers, path_of
from app.files.store import file_row, store_stream, too_large, upload_root, used_bytes
from app.records.permissions import Lookup, is_space_member
from app.records.store import get_record
from app.rpc.errors import PayloadTooLargeError, PermissionDenied, RpcError, UnauthorizedError
from app.rpc.router import INTERNAL_MESSAGE, SESSION_COOKIE, _error_response

logger = logging.getLogger(__name__)

router = APIRouter()

QUOTA_MESSAGE = "올릴 수 있는 용량을 넘었습니다."
DISK_MESSAGE = "저장 공간이 부족합니다. 관리자에게 문의하세요."
CROSS_SITE_MESSAGE = "다른 사이트에서 보낸 요청은 받을 수 없습니다."
NOT_FOUND_MESSAGE = "파일을 찾을 수 없습니다."
_LOOPBACK = re.compile(r"^(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$")


def _origin_allowed(origin: str, host: str) -> bool:
    """Origin의 호스트가 요청을 받은 Host와 같은지. 원본 originAllowed.

    개발에서는 Vite 개발 서버가 Host를 API 쪽 루프백 주소로 바꿔 넘길 수 있어 루프백끼리는 같은 앱으로 본다
    (운영은 엄격하게 같아야 한다).
    """
    try:
        origin_host = urlsplit(origin.strip()).netloc.lower()
    except ValueError:
        return False
    host = host.strip().lower()
    if not origin_host or not host:
        return False
    if origin_host == host:
        return True
    return get_settings().app_env != "production" and bool(_LOOPBACK.fullmatch(origin_host) and _LOOPBACK.fullmatch(host))


def _check_same_site(request: Request) -> None:
    """다른 사이트에서 보낸 요청 거절. 세션 쿠키가 SameSite=Lax지만 업로드는 본문 형식이 자유라 한 겹 더 막는다."""
    fetch_site = request.headers.get("sec-fetch-site")
    if fetch_site is not None and fetch_site.strip().lower() not in ("same-origin", "none"):
        raise PermissionDenied(CROSS_SITE_MESSAGE)
    origin = request.headers.get("origin")
    if origin is not None and not _origin_allowed(origin, request.headers.get("host") or ""):
        raise PermissionDenied(CROSS_SITE_MESSAGE)


def _declared_length(request: Request) -> int | None:
    raw = request.headers.get("content-length")
    if raw is None or not raw.strip().isdigit():
        return None
    return int(raw.strip())


@router.post("/api/upload")
async def upload(request: Request, db: Annotated[AsyncSession, Depends(get_db)]) -> Response:
    try:
        _check_same_site(request)
        user_id = await user_for_token(db, request.cookies.get(SESSION_COOKIE))
        if not user_id:
            raise UnauthorizedError("로그인이 필요합니다.")
        settings = get_settings()
        max_bytes = settings.upload_max_bytes
        declared = _declared_length(request)
        if declared is not None and declared > max_bytes:
            raise too_large(max_bytes)
        root = upload_root()
        root.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(root).free - (declared or 0) < settings.upload_min_free_bytes:
            raise PayloadTooLargeError(DISK_MESSAGE)
        limit = max_bytes
        quota_bound = False
        quota = settings.upload_user_quota_bytes
        if quota > 0:
            remaining = quota - await used_bytes(db, user_id)
            if remaining <= 0 or (declared is not None and declared > remaining):
                raise PayloadTooLargeError(QUOTA_MESSAGE)
            if remaining < limit:
                limit, quota_bound = remaining, True
        params = request.query_params
        # 파일은 올린 사람이 그 워크스페이스 멤버일 때만 그 워크스페이스 것으로 적는다(원본과 같음).
        # blockId는 원본에서 감사 기록에만 쓰여 받기만 하고 쓰지 않는다.
        space_id = params.get("spaceId") or None
        if space_id and not is_space_member(await get_record(db, "space", space_id), user_id):
            space_id = None
        claimed = params["type"] if "type" in params else request.headers.get("content-type")
        # 사전 검사가 연 읽기 트랜잭션을 끝내 연결을 풀에 돌려준다. 본문을 클라이언트 속도로 받는 동안
        # 연결을 "idle in transaction"으로 붙잡지 않게 한다(줄 넣기·커밋은 다 받은 뒤 새 트랜잭션에서).
        await db.rollback()
        try:
            stored = await store_stream(
                db, request.stream(), name=params.get("name", "file"), claimed_mime=claimed,
                user_id=user_id, space_id=space_id, max_bytes=limit,
            )
        except PayloadTooLargeError:
            if quota_bound:
                raise PayloadTooLargeError(QUOTA_MESSAGE) from None
            raise
    except ClientDisconnect:
        # 받는 중 연결이 끊겼다: 임시 파일은 store_stream이 지웠고, 응답을 받을 사람도 없다.
        return Response(status_code=400)
    except RpcError as err:
        return _error_response(err.status, err.name, err.message)
    except Exception:
        error_id = uuid.uuid4().hex
        logger.exception("업로드 처리 중 오류 (errorId=%s)", error_id)
        return _error_response(500, "InternalError", INTERNAL_MESSAGE, error_id)
    return JSONResponse({"url": stored.url, "id": stored.id, "name": stored.name, "size": stored.size, "mime": stored.mime})


def _not_found() -> Response:
    # 원본도 글자 404. 없는 파일과 권한 없는 파일을 구분하지 않는다(존재를 알리지 않음)
    return PlainTextResponse(NOT_FOUND_MESSAGE, status_code=404)


async def _serve_file(request: Request, db: AsyncSession, file_id: str) -> Response:
    """권한을 확인하고 파일을 보낸다. 판단에 쓴 DB 트랜잭션은 응답을 흘려보내기 전에 끝낸다(연결을 붙잡지 않음)."""
    try:
        row = await file_row(db, file_id)
        if row is None:
            return _not_found()
        user_id = await user_for_token(db, request.cookies.get(SESSION_COOKIE))
        allowed = await can_read_file(Lookup(db), file_id, user_id, row=row)
    finally:
        # 읽기만 했다. FileResponse는 핸들러가 돌아간 뒤 파일을 흘려보내므로 그동안 연결을 풀에 돌려준다
        await db.rollback()
    if not allowed:
        return _not_found()
    path = path_of(upload_root(), file_id)
    if not path.is_file():
        return _not_found()
    headers = file_headers(
        row["name"], row["mime"], download=request.query_params.get("download") == "1",
        private=row["private"], render=row["render"],
    )
    media_type = headers.pop("Content-Type")
    # Range 요청(동영상 탐색)·HEAD는 Starlette FileResponse가 처리한다(206, 본문 없음)
    return FileResponse(path, headers=headers, media_type=media_type)


# 판단에 쓴 DB 세션은 핸들러가 끝나면 닫는다(scope="function": 응답 본문을 보내기 전에 정리)
FileDb = Annotated[AsyncSession, Depends(get_db, scope="function")]


@router.api_route("/files/{file_id}/{name:path}", methods=["GET", "HEAD"])
async def download(request: Request, file_id: str, name: str, db: FileDb) -> Response:
    """`name`은 무시한다(헤더에는 저장된 이름을 쓴다)."""
    return await _serve_file(request, db, file_id)


@router.api_route("/files/{file_id}", methods=["GET", "HEAD"])
async def download_without_name(request: Request, file_id: str, db: FileDb) -> Response:
    """이름 없는 주소(원본 fileIdFromUrl이 받는 모양)."""
    return await _serve_file(request, db, file_id)
