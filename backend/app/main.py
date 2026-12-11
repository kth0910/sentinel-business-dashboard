from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

import app.auth.handlers  # noqa: F401  (RPC 처리 함수 등록)
import app.records.handlers  # noqa: F401  (레코드 RPC 처리 함수 등록)
import app.members.workspace  # noqa: F401  (멤버 초대·조회 RPC 등록)
import app.members.requests  # noqa: F401  (멤버 추가 요청·승인 RPC 등록)
import app.members.invite_link  # noqa: F401  (워크스페이스 초대 링크 RPC 등록)
import app.members.teams  # noqa: F401  (페이지를 팀스페이스로 바꾸기·기본 팀스페이스 RPC 등록)
import app.members.team_invite  # noqa: F401  (팀스페이스 초대 링크 RPC 등록)
import app.members.groups  # noqa: F401  (권한 그룹 RPC 등록)
import app.members.people  # noqa: F401  (사람 디렉터리·프로필·검색 RPC 등록)
import app.members.guests  # noqa: F401  (게스트 목록·빼기·멤버로 올리기·멤버 요청 RPC 등록)
import app.databases.reads  # noqa: F401  (데이터베이스 읽기 RPC 등록)
import app.databases.rows  # noqa: F401  (데이터베이스 행 복제·CSV 가져오기 RPC 등록)
import app.databases.duplicate  # noqa: F401  (블록·데이터베이스 복제 RPC 등록)
import app.notifications.inbox  # noqa: F401  (받은 편지함 RPC 등록)
import app.notifications.follows  # noqa: F401  (페이지 알림 받기 설정 RPC 등록)
import app.notifications.comments  # noqa: F401  (댓글·반응 알림 RPC 등록)
import app.notifications.mentions  # noqa: F401  (본문 멘션 알림 RPC 등록)
import app.notifications.requests  # noqa: F401  (팀스페이스 참여 요청 RPC와 access_requests 테이블 등록)
import app.notifications.reminders  # noqa: F401  (리마인더 작업 처리기와 reminder_log 테이블 등록)
import app.databases.templates  # noqa: F401  (데이터베이스 템플릿 적용 RPC 등록)
import app.search.quickfind  # noqa: F401  (빠른 찾기 검색 RPC 등록)
import app.search.links  # noqa: F401  (백링크·동기화 블록 참조 RPC 등록)
import app.files.refs  # noqa: F401  (file_refs 테이블 등록)
import app.files.emoji  # noqa: F401  (사용자 정의 이모지 RPC 등록)
import app.links.handlers  # noqa: F401  (링크 미리보기 RPC 등록: 북마크·링크 멘션·임베드)
import app.sharing.menu  # noqa: F401  (공유 메뉴 RPC 등록)
import app.account.sessions  # noqa: F401  (기기 목록·다른 기기 로그아웃 RPC 등록)
import app.account.password  # noqa: F401  (비밀번호 바꾸기·계정 보안 정보 RPC 등록)
import app.account.deletion  # noqa: F401  (워크스페이스 삭제·계정 삭제 RPC 등록)
import app.history.versions  # noqa: F401  (버전 기록 RPC 등록)
import app.history.updates  # noqa: F401  (업데이트·분석·조회 기록 RPC 등록)
import app.history.trash  # noqa: F401  (휴지통 목록·영구 삭제 RPC 등록)
import app.history.retention  # noqa: F401  (기록 정리 예약 작업 처리기 등록)
import app.history.trash_retention  # noqa: F401  (휴지통 자동 비우기 예약 작업 처리기 등록)
import app.transfer.rpcs  # noqa: F401  (가져오기·내보내기·다른 워크스페이스로 복제 RPC 등록)
import app.templates.gallery  # noqa: F401  (템플릿 갤러리 RPC와 template_adds·template_reviews 테이블 등록)
import app.wiki.wiki  # noqa: F401  (위키 만들기·되돌리기 RPC 등록)
import app.wiki.verify  # noqa: F401  (페이지 검증 RPC와 검증 만료 작업 처리기 등록)
import app.automations.handlers  # noqa: F401  (자동화·반복 템플릿·버튼 서버 단계 RPC, 자동화 작업 처리기와 automation_runs 테이블 등록)
import app.forms.handlers  # noqa: F401  (양식 응답 RPC 등록)
import app.library  # noqa: F401  (라이브러리 페이지 정보 RPC 등록)
from app.admin.routes import router as admin_router
from app.auth.providers import get_auth_provider
from app.config import get_settings
from app.db import SessionLocal, get_db
from app.files.routes import router as files_router  # (업로드·내려받기 경로와 files 테이블 등록)
from app.notifications.scheduler import Scheduler
from app.realtime.endpoint import hub
from app.realtime.endpoint import router as ws_router
from app.records.apply import on_commit
from app.rpc.router import router as rpc_router

_hooked = False


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    # 예약 작업 실행기(리마인더 등). 테스트의 ASGITransport는 수명 주기를 돌리지 않아 켜지지 않는다.
    scheduler = Scheduler(SessionLocal)
    scheduler.start()
    try:
        yield
    finally:
        await scheduler.stop()


def create_app() -> FastAPI:
    app = FastAPI(title="Sentinel Workspace", lifespan=lifespan)
    app.state.auth_provider = get_auth_provider(get_settings())

    @app.get("/api/health")
    async def health(db: Annotated[AsyncSession, Depends(get_db)]) -> dict[str, str]:
        await db.execute(text("SELECT 1"))
        return {"status": "ok", "db": "ok"}

    app.include_router(rpc_router)
    app.include_router(files_router)
    app.include_router(ws_router)
    app.include_router(admin_router)
    global _hooked
    if not _hooked:  # create_app이 여러 번 불려도 방송 훅은 한 번만 등록한다
        on_commit(hub.broadcast)
        _hooked = True
    if get_settings().web_dist:
        mount_web(app, Path(get_settings().web_dist))
    return app


def mount_web(app: FastAPI, dist: Path) -> None:
    """화면 빌드본을 내보낸다. 있는 파일은 그대로, 나머지 경로(화면 안 주소)는 index.html. API·파일 경로는 건드리지 않는다."""
    root = dist.resolve()
    index = root / "index.html"
    if not index.is_file():
        raise RuntimeError(f"WEB_DIST에 index.html이 없습니다: {root}")

    @app.get("/{path:path}", include_in_schema=False)
    async def web(path: str) -> FileResponse:
        # /files 아래 주소는 내려받기 경로가 받는다(모양이 틀린 주소도 화면 대신 404). /admin 아래도 화면으로 넘기지 않는다
        if path.split("/", 1)[0] in ("api", "ws", "files", "admin"):
            raise HTTPException(status_code=404)
        file = (root / path).resolve()
        if path and file.is_file() and file.is_relative_to(root):
            return FileResponse(file)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})


app = create_app()
