"""검색 테스트 도우미(수집 대상 아님): 페이지 만들기, 색인 줄 읽기, 실행한 SQL 세기."""
from contextlib import contextmanager
from types import SimpleNamespace

from sqlalchemy import event, select

from app.records.store import new_id, now_ms, search_index
from tests.test_apply_changes import apply, op, tx


async def make_page(
    client, space_id: str, parent_id: str, title: str, *texts: str, parent_table: str = "block", kind: str = "text",
) -> dict:
    """applyChanges 한 번으로 페이지 하나와 그 아래 `kind` 블록들을 만든다(화면처럼 만든 시각을 넣는다).
    {"page": ID, "blocks": [ID...]}"""
    pid = new_id()
    now = now_ms()
    kids = [new_id() for _ in texts]
    ops = [
        op("block", pid, [], "set", {
            "id": pid, "type": "page", "properties": {"title": [[title]]}, "parent_id": parent_id,
            "parent_table": parent_table, "alive": True, "space_id": space_id, "created_time": now, "last_edited_time": now,
        }, space_id=space_id),
    ]
    if parent_table == "block":
        ops.append(op("block", parent_id, ["content"], "listAfter", {"id": pid}, space_id=space_id))
    for k, t in zip(kids, texts):
        ops.append(op("block", k, [], "set", {
            "id": k, "type": kind, "properties": {"title": [[t]]}, "parent_id": pid,
            "parent_table": "block", "alive": True, "space_id": space_id,
        }, space_id=space_id))
        ops.append(op("block", pid, ["content"], "listAfter", {"id": k}, space_id=space_id))
    res = await apply(client, tx(*ops))
    assert res.status_code == 200, res.text
    return {"page": pid, "blocks": kids}


async def index_rows_of(db, block_id: str) -> set[tuple[str, str]]:
    res = await db.execute(select(search_index.c.kind, search_index.c.text).where(search_index.c.block_id == block_id))
    return {(r.kind, r.text) for r in res}


@contextmanager
def count_sql(engine, needle: str | None = None):
    """실행한 SQL 수를 센다(needle이 있으면 그 글자가 든 SQL만). 끝난 뒤 `.value`."""
    counter = SimpleNamespace(value=0)

    def before(conn, cursor, statement, parameters, context, executemany):
        if needle is None or needle in statement:
            counter.value += 1

    event.listen(engine, "before_cursor_execute", before)
    try:
        yield counter
    finally:
        event.remove(engine, "before_cursor_execute", before)
