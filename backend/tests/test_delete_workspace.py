"""워크스페이스 영구 삭제(원본 workspace.ts deleteWorkspace — 원본은 표시만, 여기서는 데이터를 지운다)."""
from pathlib import Path

import pytest
from sqlalchemy import func, insert, select

from app.account import deletion
from app.config import get_settings
from app.databases.rowdefaults import auto_increment_counters
from app.files.refs import file_refs
from app.files.rules import path_of
from app.files.store import files
from app.history.store import page_activity
from app.members.team_invite import team_invite_links
from app.notifications.notify import push_notification
from app.notifications.requests import access_requests, create_request
from app.records.seed import space_view_of
from app.records.serverwrite import ServerWrite
from app.records.store import block_links, changes, get_record, records, search_index
from tests.comment_fixtures import add_thread
from tests.db_fixtures import add_permissions, create_database, text
from tests.file_fixtures import PNG_1PX, upload, upload_dir  # noqa: F401  (upload_dir는 픽스처)
from tests.members_fixtures import add_now, as_user, call, hooks, mws  # noqa: F401


@pytest.fixture(autouse=True)
def _deletion_enabled(monkeypatch):
    """삭제는 사용자 결정으로 막혀 있다(test_deletion_disabled). 여기서는 다시 열 때를 위해 삭제 경로 자체를 검사한다."""
    monkeypatch.setattr(deletion, "DELETION_ENABLED", True)
from tests.test_file_refs import add_image

NAME = "영업팀"


async def _count(db, table, *conds) -> int:
    return (await db.execute(select(func.count()).select_from(table).where(*conds))).scalar_one()


async def _team_home(db, space_id: str) -> str:
    space = await get_record(db, "space", space_id)
    team = await get_record(db, "team", space["default_team_ids"][0])
    return team["team_pages"][0]


async def _upload(client, space_id: str) -> tuple[str, str]:
    res = await upload(client, PNG_1PX, space_id=space_id)
    assert res.status_code == 200, res.text
    return res.json()["id"], res.json()["url"]


async def _delete(client, space_id, name=NAME):
    return await call(client, "deleteWorkspace", {"spaceId": space_id, "confirmName": name})


async def test_delete_workspace_rules(client, db, mws, monkeypatch):
    x = mws["space"]
    await add_now(db, x, mws["u2"], "editor")
    await add_now(db, x, mws["u3"], "membership_admin")
    await db.commit()

    client.cookies.clear()
    assert (await _delete(client, x)).status_code == 401
    for email in ("kim@example.com", "lee@example.com", "park@example.com"):  # 멤버, 멤버 관리자, 멤버 아님
        await as_user(client, email)
        res = await _delete(client, x)
        assert res.status_code == 403, email
        assert res.json()["message"] == "워크스페이스 소유자만 워크스페이스를 지울 수 있습니다."

    await as_user(client, "hong@example.com")
    for wrong in ("영업", "", None, ["영업팀"]):
        res = await _delete(client, x, wrong)
        assert res.status_code == 400
        assert res.json()["message"] == "워크스페이스 이름이 일치하지 않습니다."
    for missing in ("없는-공간", None, 3):
        assert (await call(client, "deleteWorkspace", {"spaceId": missing, "confirmName": NAME})).status_code == 404

    monkeypatch.setattr(get_settings(), "default_space_id", x)
    res = await _delete(client, x)
    assert res.status_code == 400
    assert res.json()["message"] == "기본 워크스페이스는 지울 수 없습니다. 서버 설정 DEFAULT_SPACE_ID를 먼저 바꾸세요."
    assert await get_record(db, "space", x) is not None

    monkeypatch.setattr(get_settings(), "default_space_id", None)
    # 이름 앞뒤 공백은 무시한다(원본과 같음)
    assert (await _delete(client, x, f"  {NAME} ")).status_code == 200
    assert await get_record(db, "space", x) is None


async def test_delete_workspace_purges_only_that_space(client, db, mws, upload_dir, hooks):
    x, u1, u2, u4 = mws["space"], mws["u1"], mws["u2"], mws["u4"]
    await add_now(db, x, u2, "editor")
    await db.commit()
    await as_user(client, "hong@example.com")
    y = (await call(client, "createWorkspace", {"name": "기획팀"})).json()["spaceId"]
    x_home, y_home = mws["team_home"], await _team_home(db, y)

    # X: 데이터베이스와 행, 댓글, 이미지(파일 A는 X에만, 파일 B는 X와 Y에), 방문 기록
    dbx = await create_database(client, x, x_home, rows=[{"title": "첫 행"}])
    await add_thread(client, x_home, x, text("확인 부탁해요"))
    file_a, url_a = await _upload(client, x)
    file_b, url_b = await _upload(client, x)
    file_c, url_c = await _upload(client, y)
    for space, page, url in ((x, x_home, url_a), (x, x_home, url_b), (y, y_home, url_b), (y, y_home, url_c)):
        _, res = await add_image(client, space, page, url)
        assert res.status_code == 200, res.text
    assert (await call(client, "markPageVisited", {"block": {"id": x_home}})).status_code == 200
    assert (await call(client, "markPageVisited", {"block": {"id": y_home}})).status_code == 200
    # 게스트(u4)에게 X 페이지 공유
    await add_permissions(db, x_home, {"type": "user_permission", "user_id": u4, "role": "reader"})

    # 레코드가 아닌 표의 줄
    y_team = (await get_record(db, "space", y))["default_team_ids"][0]
    async with ServerWrite(db) as w:
        await push_notification(w, user_id=u2, space_id=x, type="comment", navigable_block_id=x_home)
        await push_notification(w, user_id=u1, space_id=y, type="comment", navigable_block_id=y_home)
        await create_request(w.db, kind="page_access", target_id=x_home, space_id=x, requester_id=u4, message=None, role="reader")
        await create_request(w.db, kind="page_access", target_id=y_home, space_id=y, requester_id=u4, message=None, role="reader")
    await db.execute(insert(block_links).values([
        {"block_id": x_home, "kind": "page", "target_id": y_home},
        {"block_id": y_home, "kind": "page", "target_id": x_home},
        {"block_id": y_home, "kind": "sync", "target_id": "남는-대상"},
    ]))
    await db.execute(insert(team_invite_links).values([
        {"team_id": mws["team"], "code": "x" * 20, "created_by": u1, "created_time": 1},
        {"team_id": y_team, "code": "y" * 20, "created_by": u1, "created_time": 1},
    ]))
    await db.execute(insert(auto_increment_counters).values([
        {"collection_id": dbx["collection"], "property_id": "id", "next": 3},
        {"collection_id": "다른-데이터베이스", "property_id": "id", "next": 7},
    ]))
    await db.commit()

    async def snapshot(space_id):
        return {
            "records": await _count(db, records, records.c.space_id == space_id),
            "changes": await _count(db, changes, changes.c.space_id == space_id),
            "search": await _count(db, search_index, search_index.c.space_id == space_id),
            "refs": await _count(db, file_refs, file_refs.c.space_id == space_id),
            "requests": await _count(db, access_requests, access_requests.c.space_id == space_id),
            "activity": await _count(db, page_activity, page_activity.c.space_id == space_id),
        }

    before_x = await snapshot(x)
    assert all(before_x.values()), before_x
    before_y = await snapshot(y)
    assert all(before_y.values()), before_y
    sv2 = await space_view_of(db, u2, x)
    assert sv2 is not None

    hooks.clear()
    res = await _delete(client, x)
    assert res.status_code == 200, res.text
    assert res.json() == {}

    assert await snapshot(x) == {k: 0 for k in before_x}
    assert await snapshot(y) == before_y
    assert await get_record(db, "space", x) is None
    for table, id in (("block", x_home), ("collection", dbx["collection"]), ("block", dbx["rows"][0]), ("team", mws["team"])):
        assert await get_record(db, table, id) is None, (table, id)
    assert await get_record(db, "block", y_home) is not None
    assert {tuple(r) for r in await db.execute(select(block_links.c.block_id, block_links.c.target_id))} == {
        (y_home, "남는-대상"),
    }
    assert set((await db.execute(select(team_invite_links.c.team_id))).scalars()) == {y_team}
    assert set((await db.execute(select(auto_increment_counters.c.collection_id))).scalars()) == {"다른-데이터베이스"}

    # 파일: X에만 쓰인 A는 줄과 디스크 파일이 지워지고, Y에도 쓰인 B와 Y의 C는 남는다
    root = Path(upload_dir)
    left = set((await db.execute(select(files.c.id))).scalars())
    assert left == {file_b, file_c}
    assert not path_of(root, file_a).exists()
    assert path_of(root, file_b).is_file() and path_of(root, file_c).is_file()

    # 멤버: user_root에서 빠지고 계정 데이터에 X가 없다. 방송에 죽은 space_view가 간다
    root2 = await get_record(db, "user_root", u2)
    assert sv2["id"] not in (root2.get("space_views") or [])
    sent = [ch.record for changes_, _ in hooks for ch in changes_ if ch.table == "space_view"]
    assert any(r["id"] == sv2["id"] and r.get("alive") is False for r in sent)
    await as_user(client, "kim@example.com")
    rm = (await call(client, "loadAccountData")).json()["recordMap"]
    assert x not in (rm.get("space") or {})

    # 게스트는 공유받았던 페이지를 열 수 없다
    await as_user(client, "park@example.com")
    rm = (await call(client, "loadPage", {"pageId": x_home})).json()["recordMap"]
    assert x_home not in (rm.get("block") or {})
    shared = (await call(client, "getSharedWithMe", {})).json()
    assert x_home not in str(shared)
