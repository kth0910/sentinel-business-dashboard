"""사내 사용 통계: 로그인한 사람의 요청을 날짜(한국 시간)·사람·이벤트별 횟수로 쌓는다(마이그레이션 0015_usage_daily).

- 이벤트 이름: `rpc:<RPC 이름>` (성공한 요청마다), applyChanges 안의 연산은 `write:<테이블>`(요청마다 테이블당 한 번)과
  `create:<블록 종류>`(새 블록을 만든 연산마다). 페이지 내용·제목 같은 값은 남기지 않는다.
- 통계(getUsageStats)는 워크스페이스 소유자·멤버 관리자만 본다.
"""
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Column, Integer, String, Table, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Base
from app.members.common import member_ids, require_admin
from app.records.permissions import Lookup
from app.records.store import now_ms
from app.databases.common import require_user
from app.rpc.errors import NotFoundError, ValidationError
from app.rpc.registry import RpcContext, rpc

KST = ZoneInfo("Asia/Seoul")
MAX_EVENTS = 50  # 요청 하나가 남기는 이벤트 수 상한(큰 트랜잭션이 표를 부풀리지 않게)

usage_daily = Table(
    "usage_daily",
    Base.metadata,
    Column("day", String, primary_key=True),  # "YYYY-MM-DD" (한국 시간)
    Column("user_id", String, primary_key=True),
    Column("event", String, primary_key=True),
    Column("count", Integer, nullable=False),
)


def day_of(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, KST).strftime("%Y-%m-%d")


def events_for(name: str, body: dict[str, Any]) -> dict[str, int]:
    """성공한 RPC 하나가 남길 이벤트와 횟수."""
    events = {f"rpc:{name}": 1}
    if name != "applyChanges":
        return events
    for t in body.get("transactions") or []:
        for op in (t.get("operations") if isinstance(t, dict) else None) or []:
            if not isinstance(op, dict):
                continue
            table = (op.get("pointer") or {}).get("table") if isinstance(op.get("pointer"), dict) else None
            if isinstance(table, str) and table:
                events[f"write:{table}"] = 1
            args = op.get("args")
            if (table == "block" and op.get("command") == "set" and not op.get("path")
                    and isinstance(args, dict) and isinstance(args.get("type"), str)):
                key = f"create:{args['type']}"
                events[key] = events.get(key, 0) + 1
            if len(events) >= MAX_EVENTS:
                return events
    return events


async def record_usage(db: AsyncSession, user_id: str, events: dict[str, int]) -> None:
    """오늘 줄에 횟수를 더한다(없으면 만든다)."""
    day = day_of(now_ms())
    stmt = insert(usage_daily).values([{"day": day, "user_id": user_id, "event": e, "count": n} for e, n in events.items()])
    await db.execute(stmt.on_conflict_do_update(
        index_elements=["day", "user_id", "event"], set_={"count": usage_daily.c.count + stmt.excluded.count}))
    await db.commit()


@rpc("getUsageStats")
async def get_usage_stats(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """워크스페이스 사용 통계: 날마다 활성 사용자(DAU), 기간 활성 사용자, 이벤트별 횟수·사람 수(많은 순)."""
    uid = require_user(ctx)
    space_id = body.get("spaceId")
    space = await Lookup(ctx.db).space(space_id) if isinstance(space_id, str) and space_id else None
    if not space:
        raise NotFoundError("워크스페이스를 찾을 수 없습니다.")
    require_admin(space, uid)
    days = body.get("days", 30)
    if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 90:
        raise ValidationError("days는 1~90 사이 정수여야 합니다.")
    today = datetime.fromtimestamp(now_ms() / 1000, KST).date()
    dates = [(today - timedelta(days=days - 1 - i)).isoformat() for i in range(days)]
    # shortcut: 이벤트에 워크스페이스를 남기지 않아 지금 멤버의 모든 활동을 센다(여러 워크스페이스에 속한 사람은 겹침),
    # 워크스페이스별로 정확히 나눠야 하면 이벤트에 space_id를 더할 것
    members = member_ids(space)
    scope = (usage_daily.c.day >= dates[0], usage_daily.c.user_id.in_(members))
    daily = dict((await ctx.db.execute(
        select(usage_daily.c.day, func.count(func.distinct(usage_daily.c.user_id))).where(*scope).group_by(usage_daily.c.day)
    )).all())
    active = (await ctx.db.execute(select(func.count(func.distinct(usage_daily.c.user_id))).where(*scope))).scalar_one()
    features = (await ctx.db.execute(
        select(usage_daily.c.event, func.sum(usage_daily.c.count).label("n"), func.count(func.distinct(usage_daily.c.user_id)).label("u"))
        .where(*scope).group_by(usage_daily.c.event).order_by(func.sum(usage_daily.c.count).desc())
    )).all()
    return {
        "days": [{"date": d, "activeUsers": daily.get(d, 0)} for d in dates],
        "activeUsers": active,
        "members": len(members),
        "events": [{"event": r.event, "count": int(r.n), "users": r.u} for r in features],
    }
