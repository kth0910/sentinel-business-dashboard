"""페이지 기록 테스트 도우미(수집 대상 아님): 시계 바꾸기, u1의 개인 페이지 P와 문단 T, 기록 표 읽기."""
import pytest
from sqlalchemy import select

from app.history import record as record_module
from app.history.store import page_activity, page_snapshots
from app.records.store import new_id
from tests.db_fixtures import private_page, text
from tests.members_fixtures import add_now, as_user, call, mws  # noqa: F401  (mws 픽스처를 함께 쓴다)
from tests.test_apply_changes import apply, op, tx

T0 = 1_800_000_000_000  # 기록 테스트의 시작 시각(ms)
MIN = 60_000


class Clock:
    def __init__(self, t: int):
        self.t = t

    def __call__(self) -> int:
        return self.t

    def tick(self, ms: int) -> int:
        self.t += ms
        return self.t


@pytest.fixture
def clock(monkeypatch):
    c = Clock(T0)
    monkeypatch.setattr(record_module, "now_ms", c)
    return c


async def set_title(client, space_id: str, block_id: str, title: str):
    res = await apply(client, tx(op("block", block_id, ["properties", "title"], "set", text(title), space_id=space_id)))
    assert res.status_code == 200, res.text
    return res


async def add_text(client, space_id: str, parent_id: str, title: str) -> str:
    bid = new_id()
    res = await apply(client, tx(
        op("block", bid, [], "set", {"id": bid, "type": "text", "properties": {"title": text(title)}, "parent_id": parent_id,
                                     "parent_table": "block", "alive": True, "space_id": space_id}, space_id=space_id),
        op("block", parent_id, ["content"], "listAfter", {"id": bid}, space_id=space_id),
    ))
    assert res.status_code == 200, res.text
    return bid


async def add_page(client, space_id: str, parent_id: str, title: str) -> str:
    bid = new_id()
    res = await apply(client, tx(
        op("block", bid, [], "set", {"id": bid, "type": "page", "properties": {"title": text(title)}, "parent_id": parent_id,
                                     "parent_table": "block", "alive": True, "space_id": space_id}, space_id=space_id),
        op("block", parent_id, ["content"], "listAfter", {"id": bid}, space_id=space_id),
    ))
    assert res.status_code == 200, res.text
    return bid


async def activities(db, page_id: str) -> list:
    q = select(page_activity).where(page_activity.c.page_id == page_id).order_by(page_activity.c.created_time)
    return list((await db.execute(q)).all())


async def snapshots(db, page_id: str) -> list:
    q = select(page_snapshots).where(page_snapshots.c.page_id == page_id).order_by(page_snapshots.c.created_time)
    return list((await db.execute(q)).all())


def titles(snapshot) -> dict[str, str]:
    """버전 안 블록 ID → 제목 글자."""
    out = {}
    for b in snapshot.data.get("blocks") or []:
        out[b["id"]] = "".join(part[0] for part in (b.get("properties") or {}).get("title") or [])
    return out


@pytest.fixture
async def hws(client, db, mws, clock):
    """mws에 u2·u3 editor 멤버. u1의 개인 페이지 P(제목 "보고서")와 문단 T("첫 줄"). u1로 로그인, 기록은 비운 상태."""
    await add_now(db, mws["space"], mws["u2"], "editor")
    await add_now(db, mws["space"], mws["u3"], "editor")
    await db.commit()
    await as_user(client, "hong@example.com")
    sp = mws["space"]
    p = await private_page(client)
    await set_title(client, sp, p, "보고서")
    t = await add_text(client, sp, p, "첫 줄")
    from sqlalchemy import delete

    await db.execute(delete(page_activity))
    await db.execute(delete(page_snapshots))
    await db.commit()
    return {**mws, "P": p, "T": t}
