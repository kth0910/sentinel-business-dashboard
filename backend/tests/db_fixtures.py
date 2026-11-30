"""데이터베이스 테스트 도우미(수집 대상 아님): 개인 페이지 아래에 데이터베이스와 행을 만든다."""
from collections.abc import Sequence

import pytest

from app.records.seed import save
from app.records.store import get_record, new_id
from tests.members_fixtures import add_now, as_user, call, hooks, mws  # noqa: F401  (mws·hooks 픽스처를 함께 쓴다)
from tests.test_apply_changes import apply, op, tx


def person(*uids) -> list:
    """사람 속성 값: 사용자 ID마다 ["‣", [["u", id]]]."""
    return [["‣", [["u", u]]] for u in uids]


def text(s: str) -> list:
    return [[s]]


async def private_page(client) -> str:
    """지금 로그인한 사람의 첫 개인 페이지(환영 페이지) ID."""
    rm = (await call(client, "loadAccountData")).json()["recordMap"]
    view = next(e["value"]["value"] for e in rm["space_view"].values())
    return view["private_pages"][0]


async def create_database(
    client, space_id: str, parent_id: str, *, schema: dict | None = None, rows: Sequence[dict] = (),
    full_page: bool = False, fmt: dict | None = None,
) -> dict:
    """화면 createDatabase.ts와 같은 연산으로 데이터베이스(블록·collection·표 보기)와 행을 한 번에 만든다.

    rows의 각 항목: {"title": str, "props": dict, "template": bool}. 반환: {"block", "collection", "view", "rows": [행 ID...]}
    """
    block_id, col_id, view_id = new_id(), new_id(), new_id()
    pointer = {"id": col_id, "table": "collection", "spaceId": space_id}
    sid = space_id
    ops = [
        op("block", block_id, [], "set", {
            "id": block_id, "type": "collection_view_page" if full_page else "collection_view", "properties": {},
            "format": {"collection_pointer": pointer}, "collection_id": col_id, "view_ids": [],
            "parent_id": parent_id, "parent_table": "block", "alive": True, "space_id": sid,
        }, space_id=sid),
        op("block", parent_id, ["content"], "listAfter", {"id": block_id}, space_id=sid),
        op("collection", col_id, [], "set", {
            "id": col_id, "name": [], "schema": schema or {"title": {"name": "이름", "type": "title"}},
            "format": fmt or {}, "parent_id": block_id, "parent_table": "block", "alive": True,
            "space_id": sid, "template_pages": [],
        }, space_id=sid),
        op("collection_view", view_id, [], "set", {
            "id": view_id, "type": "table", "name": "표", "format": {"collection_pointer": pointer,
                                                                    "table_properties": [{"property": "title", "width": 280}]},
            "parent_id": block_id, "parent_table": "block", "alive": True, "space_id": sid, "page_sort": [],
        }, space_id=sid),
        op("block", block_id, ["view_ids"], "listAfter", {"id": view_id}, space_id=sid),
    ]
    row_ids: list[str] = []
    for i, r in enumerate(rows):
        rid = new_id()
        row_ids.append(rid)
        ops.append(op("block", rid, [], "set", {
            "id": rid, "type": "page", "properties": {"title": text(r.get("title", "")), **(r.get("props") or {})},
            "parent_id": col_id, "parent_table": "collection", "alive": True, "space_id": sid,
            "created_time": i + 1, **({"is_template": True} if r.get("template") else {}),
        }, space_id=sid))
    res = await apply(client, tx(*ops))
    assert res.status_code == 200, res.text
    return {"block": block_id, "collection": col_id, "view": view_id, "rows": row_ids}


async def set_fields(db, table: str, id: str, **fields) -> dict:
    """저장된 레코드에 필드를 덮어쓴다(guard를 거치지 않는 준비용)."""
    rec = await get_record(db, table, id)
    assert rec is not None, f"{table}:{id} 없음"
    rec.update(fields)
    await save(db, table, rec)
    await db.commit()
    return rec


async def add_permissions(db, block_id: str, *perms: dict) -> None:
    """블록의 permissions 목록 끝에 붙인다."""
    rec = await get_record(db, "block", block_id)
    await set_fields(db, "block", block_id, permissions=[*(rec.get("permissions") or []), *perms])


@pytest.fixture
async def dbws(client, db, mws):
    """mws에 u2·u3을 editor 멤버로 넣고, u1로 로그인한 상태에서 u1의 개인 페이지 ID를 private로 더해 돌려준다.

    개인 페이지 아래 데이터베이스는 공유한 사람만 볼 수 있다."""
    await add_now(db, mws["space"], mws["u2"], "editor")
    await add_now(db, mws["space"], mws["u3"], "editor")
    await db.commit()
    await as_user(client, "hong@example.com")
    return {**mws, "private": await private_page(client)}
