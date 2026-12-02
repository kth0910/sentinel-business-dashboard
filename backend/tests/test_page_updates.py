"""업데이트와 분석: getPageUpdates(편집 비교·댓글·공유 변경), recordPageView, getPageStats."""
from sqlalchemy import select

from app.history.store import page_activity, page_views
from app.records.store import get_record
from tests.comment_fixtures import add_thread
from tests.db_fixtures import add_permissions, set_fields, text
from tests.history_fixtures import (  # noqa: F401  (픽스처)
    MIN,
    T0,
    activities,
    add_page,
    add_text,
    clock,
    hws,
    set_title,
)
from tests.members_fixtures import as_user, call, mws  # noqa: F401
from tests.share_fixtures import perm
from tests.test_apply_changes import apply, op, tx


async def _updates(client, page_id):
    res = await call(client, "getPageUpdates", {"pageId": page_id})
    assert res.status_code == 200, res.text
    return res.json()


async def test_updates_lists_edits_with_diff(client, db, hws, clock):
    sp, p, t = hws["space"], hws["P"], hws["T"]
    await set_title(client, sp, t, "하나")
    await set_title(client, sp, p, "새 보고서")
    clock.tick(6 * MIN)
    t2 = await add_text(client, sp, p, "새 문단")
    body = await _updates(client, p)
    edits = [i for i in body["items"] if i["kind"] in ("created", "edited")]
    assert len(edits) == 2
    newest, older = edits
    assert newest["time"] > older["time"]
    assert [c["id"] for c in newest["changes"]] == [t2] and newest["changes"][0]["status"] == "added"
    assert newest["snapshotId"] is None  # 아직 버전이 아닌 지금 페이지와 비교
    assert {"key": "title", "before": "보고서", "after": "새 보고서"} in older["props"]
    assert [(c["id"], c["status"]) for c in older["changes"]] == [(t, "edited")]
    assert older["touchedTitle"] is True
    assert older["snapshotId"]
    assert body["createdBy"] == hws["u1"]
    assert hws["u1"] in body["recordMap"]["lit_user"]


async def test_updates_include_comments_and_permissions(client, db, hws, clock):
    sp, p, t = hws["space"], hws["P"], hws["T"]
    did, cid = await add_thread(client, t, sp, text("확인 부탁"))
    assert await activities(db, p) == []  # 댓글은 편집이 아니다
    page = await get_record(db, "block", p)
    res = await apply(client, tx(op("block", p, ["permissions"], "set", [*page["permissions"], perm(hws["u2"], "reader")], space_id=sp)))
    assert res.status_code == 200, res.text
    body = await _updates(client, p)
    kinds = {i["kind"]: i for i in body["items"]}
    assert kinds["commented"]["text"] == "확인 부탁" and kinds["commented"]["discussionId"] == did
    assert cid in body["recordMap"]["comment"]
    item = kinds["permissions"]
    assert item["userId"] == hws["u1"]
    assert item["permissionChanges"] == [{"type": "user_permission", "userId": hws["u2"], "before": "none", "after": "reader"}]
    assert hws["u2"] in body["recordMap"]["lit_user"]
    # 그룹 공유는 그룹 이름과 함께(워크스페이스 멤버에게)
    space = await get_record(db, "space", sp)
    groups = [{"id": "g1", "name": "기획팀", "member_ids": [hws["u3"]]}]
    await set_fields(db, "space", sp, settings={**(space.get("settings") or {}), "groups": groups})
    page = await get_record(db, "block", p)
    clock.tick(6 * MIN)
    grp = {"type": "group_permission", "group_id": "g1", "role": "read_and_write"}
    res = await apply(client, tx(op("block", p, ["permissions"], "set", [*page["permissions"], grp], space_id=sp)))
    assert res.status_code == 200, res.text
    body = await _updates(client, p)
    first = [i for i in body["items"] if i["kind"] == "permissions"][0]
    assert first["permissionChanges"] == [
        {"type": "group_permission", "groupId": "g1", "before": "none", "after": "read_and_write", "name": "기획팀"}]


async def test_updates_respect_access(client, db, hws, clock):
    sp, p = hws["space"], hws["P"]
    c = await add_page(client, sp, p, "비밀 하위")
    await set_fields(db, "block", c, permissions_unlinked=True, permissions=[perm(hws["u1"], "editor")])
    await add_permissions(db, p, perm(hws["u2"], "reader"))
    # 읽기만 있는 사람도 업데이트를 본다. 열 수 없는 하위 페이지는 비교에 나오지 않는다
    await as_user(client, "kim@example.com")
    body = await _updates(client, p)
    assert "비밀 하위" not in str(body["items"])
    assert c not in str(body["items"])
    # 오래된 항목(블록 미리보기)도 같다
    await as_user(client, "hong@example.com")
    for i in range(31):
        clock.tick(6 * MIN)
        await set_title(client, sp, c, f"비밀 {i}")
        await set_title(client, sp, hws["T"], f"줄 {i}")
    # 활동이 하위 페이지 블록을 가리켜도(옮기기 등) 미리보기에서 빠진다
    from sqlalchemy import update

    await db.execute(update(page_activity).where(page_activity.c.page_id == p).values(data={"blocks": [c, hws["T"]]}))
    await db.commit()
    await as_user(client, "kim@example.com")
    body = (await call(client, "getPageUpdates", {"pageId": p, "limit": 200})).json()
    old = [i for i in body["items"] if "blocks" in i]
    assert old and all(b["id"] != c for i in old for b in i["blocks"])
    assert any(b["id"] == hws["T"] for i in old for b in i["blocks"])
    assert "비밀" not in str(body["items"])
    await as_user(client, "lee@example.com")
    assert (await call(client, "getPageUpdates", {"pageId": p})).status_code == 404
    assert (await call(client, "getPageStats", {"pageId": p})).status_code == 404


async def _views(db, page_id):
    return list((await db.execute(select(page_views).where(page_views.c.page_id == page_id))).all())


async def test_page_view_recorded_once_per_30_minutes(client, db, hws, clock):
    p = hws["P"]
    assert (await call(client, "recordPageView", {"pageId": p})).json() == {"recorded": True}
    clock.tick(10 * MIN)
    assert (await call(client, "recordPageView", {"pageId": p})).json() == {"recorded": True}
    assert len(await _views(db, p)) == 1
    clock.tick(25 * MIN)
    await call(client, "recordPageView", {"pageId": p})
    assert len(await _views(db, p)) == 2
    # 읽을 수 없는 페이지·없는 페이지는 남기지 않는다
    await as_user(client, "lee@example.com")
    assert (await call(client, "recordPageView", {"pageId": p})).json() == {"recorded": False}
    assert (await call(client, "recordPageView", {"pageId": "없음"})).json() == {"recorded": False}
    assert len(await _views(db, p)) == 2


async def test_page_stats(client, db, hws, clock):
    sp, p, t = hws["space"], hws["P"], hws["T"]
    await set_title(client, sp, t, "하나")
    await add_permissions(db, p, perm(hws["u2"], "reader"), perm(hws["u3"], "reader"))
    await call(client, "recordPageView", {"pageId": p})
    await as_user(client, "kim@example.com")
    await call(client, "recordPageView", {"pageId": p})
    # u3은 "내 조회 기록 표시"를 끔
    await as_user(client, "lee@example.com")
    await call(client, "recordPageView", {"pageId": p})
    from app.records.seed import save

    await save(db, "user_settings", {"id": hws["u3"], "settings": {"page_view_history": "deny"}})
    await db.commit()
    await as_user(client, "kim@example.com")
    res = await call(client, "getPageStats", {"pageId": p, "days": 7})
    assert res.status_code == 200, res.text
    body = res.json()
    assert len(body["days"]) == 7 and body["days"][-1]["total"] == 3 and body["days"][-1]["unique"] == 3
    assert body["totalViews"] == 3 and body["uniqueViews"] == 3
    assert {v["userId"] for v in body["viewers"]} == {hws["u1"], hws["u2"]}
    assert [e["userId"] for e in body["editors"]] == [hws["u1"]]
    assert body["showViewHistory"] is True and body["analyticsDisabled"] is False
    assert body["createdBy"] == hws["u1"]
    # 본인에게는 자기 조회가 보인다
    await as_user(client, "lee@example.com")
    body = (await call(client, "getPageStats", {"pageId": p})).json()
    assert len(body["days"]) == 30
    assert hws["u3"] in {v["userId"] for v in body["viewers"]}
    assert body["showViewHistory"] is False


async def test_analytics_disabled(client, db, hws, clock):
    sp, p = hws["space"], hws["P"]
    space = await get_record(db, "space", sp)
    await set_fields(db, "space", sp, settings={**(space.get("settings") or {}), "page_view_analytics": False})
    assert (await call(client, "recordPageView", {"pageId": p})).json() == {"recorded": False}
    assert await _views(db, p) == []
    body = (await call(client, "getPageStats", {"pageId": p})).json()
    assert body["analyticsDisabled"] is True and body["totalViews"] == 0


async def test_activity_table_unchanged_by_reads(client, db, hws, clock):
    await _updates(client, hws["P"])
    await call(client, "getPageStats", {"pageId": hws["P"]})
    assert list((await db.execute(select(page_activity))).all()) == []
    assert T0 == clock.t
