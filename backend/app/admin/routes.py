"""서비스 운영 대시보드(/admin): 정해 둔 IP(ADMIN_ALLOW_IPS)에서만 열린다. 다른 곳에서는 404로 존재를 숨긴다.

사무실 공인 IP라 같은 사무실 누구나 볼 수 있어 이름·이메일·페이지 제목 같은 값은 내보내지 않고 숫자만 돌려준다.
"""
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthSession, User
from app.config import get_settings
from app.db import get_db
from app.files.store import files
from app.records.pages import PAGE_TYPES
from app.records.store import now_ms, records
from app.usage import KST, usage_daily

PAGE = Path(__file__).resolve().parent / "page.html"


def require_admin_ip(request: Request) -> None:
    # nginx 없이 uvicorn이 직접 받으므로 연결 주소를 쓴다. X-Forwarded-For 같은 헤더는 위조할 수 있어 보지 않는다
    allowed = {ip.strip() for ip in get_settings().admin_allow_ips.split(",") if ip.strip()}
    if request.client is None or request.client.host not in allowed:
        raise HTTPException(status_code=404)


router = APIRouter(prefix="/admin", dependencies=[Depends(require_admin_ip)], include_in_schema=False)


@router.get("")
async def admin_page() -> FileResponse:
    return FileResponse(PAGE, headers={"Cache-Control": "no-cache"})


@router.get("/api/stats")
async def admin_stats(db: Annotated[AsyncSession, Depends(get_db)]) -> dict[str, Any]:
    async def one(stmt: Any) -> int:
        return int((await db.execute(stmt)).scalar_one() or 0)

    def users_since(day: str) -> Any:
        return select(func.count(func.distinct(usage_daily.c.user_id))).where(usage_daily.c.day >= day)

    today = datetime.fromtimestamp(now_ms() / 1000, KST).date()
    dates = [(today - timedelta(days=29 - i)).isoformat() for i in range(30)]
    recent = usage_daily.c.day >= dates[0]
    daily = dict((await db.execute(
        select(usage_daily.c.day, func.count(func.distinct(usage_daily.c.user_id))).where(recent).group_by(usage_daily.c.day)
    )).all())
    total = func.sum(usage_daily.c.count)
    events = (await db.execute(
        select(usage_daily.c.event, total.label("n"), func.count(func.distinct(usage_daily.c.user_id)).label("u"))
        .where(recent).group_by(usage_daily.c.event).order_by(total.desc(), usage_daily.c.event).limit(20)
    )).all()
    file_count, file_bytes = (await db.execute(select(func.count(), func.coalesce(func.sum(files.c.size), 0)))).one()
    try:
        disk_total, _, disk_free = shutil.disk_usage(get_settings().upload_root())
    except FileNotFoundError:
        disk_total = disk_free = 0
    return {
        "generatedAt": now_ms(),
        "totals": {
            "users": await one(select(func.count()).select_from(User)),
            # 삭제한 워크스페이스는 줄째 지워지고(purge_space), space 레코드의 alive는 보통 비어 있다
            "workspaces": await one(select(func.count()).where(records.c.tbl == "space", records.c.alive.is_not(False))),
            "pages": await one(select(func.count()).where(
                records.c.tbl == "block", records.c.alive.is_(True), records.c.data["type"].astext.in_(PAGE_TYPES))),
            "files": int(file_count),
            "fileBytes": int(file_bytes),
            "activeSessions": await one(
                select(func.count()).select_from(AuthSession).where(AuthSession.expires_at > datetime.now(timezone.utc))),
        },
        "activeUsers7d": await one(users_since(dates[-7])),
        "activeUsers30d": await one(users_since(dates[0])),
        "dau": [{"date": d, "activeUsers": daily.get(d, 0)} for d in dates],
        "topEvents": [{"event": r.event, "count": int(r.n), "users": r.u} for r in events],
        "system": {
            "dbBytes": await one(text("SELECT pg_database_size(current_database())")),
            "diskFreeBytes": disk_free,
            "diskTotalBytes": disk_total,
        },
    }
