"""오래된 페이지 기록 정리(Task 5에서 채운다)."""
from sqlalchemy.ext.asyncio import AsyncSession


async def ensure_scheduled(db: AsyncSession, now: int) -> None:
    return None
