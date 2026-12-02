"""위키와 페이지 검증(원본 api/modules/wiki.ts, verificationGuard.ts)."""
from app.notifications.notify import notifications_of
from app.notifications.scheduler import get_job
from app.records.store import get_record, new_id, now_ms
from app.records.verification import read_verification
from app.wiki.verify import fire_verification_expiry
from app.wiki.wiki import OWNER_PROP, VERIFICATION_PROP
from tests.db_fixtures import add_permissions, dbws, set_fields, text  # noqa: F401  (dbws 픽스처)
from tests.members_fixtures import as_user, call, mws  # noqa: F401  (mws 픽스처)
from tests.test_apply_changes import apply, op, tx

DAY = 86_400_000


async def _page(client, space_id: str, parent_id: str, title: str = "하위") -> str:
    pid = new_id()
    r = await apply(client, tx(
        op("block", pid, [], "set", {"id": pid, "type": "page", "properties": {"title": text(title)}, "parent_id": parent_id,
                                     "parent_table": "block", "alive": True, "space_id": space_id}, space_id=space_id),
        op("block", parent_id, ["content"], "listAfter", {"id": pid}, space_id=space_id),
    ))
    assert r.status_code == 200, r.text
    return pid


async def _wiki(client, db, ws) -> tuple[str, str, str]:
    """u1의 개인 페이지 아래 "팀 위키" 페이지(하위 페이지 하나)를 위키로. (위키 ID, 데이터 소스 ID, 하위 페이지 ID)"""
    wiki = await _page(client, ws["space"], ws["private"], "팀 위키")
    child = await _page(client, ws["space"], wiki, "온보딩")
    res = await call(client, "turnIntoWiki", {"pageId": wiki})
    assert res.status_code == 200, res.text
    return wiki, res.json()["collectionId"], child


async def test_turn_into_wiki(client, db, dbws):
    wiki, col_id, child = await _wiki(client, db, dbws)
    b = await get_record(db, "block", wiki)
    assert b["type"] == "collection_view_page" and b["collection_id"] == col_id and len(b["view_ids"]) == 3
    col = await get_record(db, "collection", col_id)
    assert col["format"]["is_wiki"] is True and col["name"] == [["팀 위키"]]
    assert col["schema"][VERIFICATION_PROP] == {"name": "검증", "type": "verification", "verifier_property": OWNER_PROP}
    views = [await get_record(db, "collection_view", v) for v in b["view_ids"]]
    assert [v["name"] for v in views] == ["홈", "모든 페이지", "내가 관리하는 페이지"] and views[0]["type"] == "page"
    row = await get_record(db, "block", child)
    assert row["parent_id"] == col_id and row["parent_table"] == "collection"
    assert row["properties"][OWNER_PROP] == [["‣", [["u", dbws["u1"]]]]]
    assert b["content"] == [child]  # 홈에서는 제자리


async def test_turn_into_wiki_rules(client, db, dbws):
    wiki, col_id, child = await _wiki(client, db, dbws)
    # 이미 행인 페이지·데이터베이스
    assert (await call(client, "turnIntoWiki", {"pageId": child})).status_code == 400
    assert (await call(client, "turnIntoWiki", {"pageId": wiki})).status_code == 400
    # 편집만 할 수 있는 사람은 위키로 바꿀 수 없다
    other = await _page(client, dbws["space"], dbws["private"], "다른 페이지")
    await add_permissions(db, other, {"type": "user_permission", "role": "read_and_write", "user_id": dbws["u2"]})
    await as_user(client, "kim@example.com")
    res = await call(client, "turnIntoWiki", {"pageId": other})
    assert res.status_code == 403 and res.json()["message"] == "전체 권한이 있어야 할 수 있습니다."
    assert (await call(client, "turnIntoWiki", {"pageId": "없는-페이지"})).status_code == 404


async def test_undo_wiki(client, db, dbws):
    wiki, col_id, child = await _wiki(client, db, dbws)
    res = await call(client, "undoWiki", {"pageId": wiki})
    assert res.status_code == 200, res.text
    b = await get_record(db, "block", wiki)
    assert b["type"] == "page" and b.get("collection_id") is None and b["properties"]["title"] == [["팀 위키"]]
    assert b["content"] == [child]
    row = await get_record(db, "block", child)
    assert row["parent_id"] == wiki and row["parent_table"] == "block" and set(row["properties"]) == {"title"}
    assert (await get_record(db, "collection", col_id))["alive"] is False
    assert (await call(client, "undoWiki", {"pageId": wiki})).status_code == 400


async def test_new_page_in_home_becomes_wiki_page(client, db, dbws):
    wiki, col_id, _ = await _wiki(client, db, dbws)
    pid = await _page(client, dbws["space"], wiki, "새 문서")
    row = await get_record(db, "block", pid)
    assert row["parent_id"] == col_id and row["parent_table"] == "collection"
    assert row["properties"][OWNER_PROP] == [["‣", [["u", dbws["u1"]]]]]
    assert pid in (await get_record(db, "block", wiki))["content"]
    # 일반 페이지 아래 새 페이지는 그대로
    plain = await _page(client, dbws["space"], dbws["private"], "그냥 페이지")
    assert (await get_record(db, "block", plain))["parent_table"] == "block"


# ---------- 검증 ----------

async def test_verify_wiki_page(client, db, dbws):
    wiki, col_id, child = await _wiki(client, db, dbws)
    exp = now_ms() + 7 * DAY
    res = await call(client, "setPageVerification", {"pageId": child, "verified": True, "expiry": exp})
    assert res.status_code == 200, res.text
    row = await get_record(db, "block", child)
    col = await get_record(db, "collection", col_id)
    info = read_verification(row, col)
    assert info["status"] == "verified" and info["verifiedBy"] == dbws["u1"] and info["expiryTime"] == exp
    job = await get_job(db, f"verification:{child}")
    assert job and job.run_at == exp and job.payload == {"pageId": child, "expiry": exp}
    # 지우면 예약도 없어진다
    res = await call(client, "setPageVerification", {"pageId": child, "verified": False})
    assert res.status_code == 200
    assert read_verification(await get_record(db, "block", child), col)["status"] == "none"
    assert await get_job(db, f"verification:{child}") is None


async def test_verify_sets_owner_when_none_and_checks_expiry(client, db, dbws):
    wiki, col_id, _ = await _wiki(client, db, dbws)
    pid = await _page(client, dbws["space"], wiki, "소유자 없음")
    await set_fields(db, "block", pid, properties={"title": text("소유자 없음")})  # 소유자 속성을 비운다
    for bad in (now_ms() - 1000, now_ms() + 11 * 365 * DAY):
        res = await call(client, "setPageVerification", {"pageId": pid, "verified": True, "expiry": bad})
        assert res.status_code == 400 and res.json()["message"] == "앞으로의 날짜를 고르세요."
    res = await call(client, "setPageVerification", {"pageId": pid, "verified": True, "expiry": None})
    assert res.status_code == 200
    row = await get_record(db, "block", pid)
    assert row["properties"][OWNER_PROP] == [["‣", [["u", dbws["u1"]]]]]
    assert read_verification(row, await get_record(db, "collection", col_id))["expiryTime"] is None


async def test_only_owners_verify(client, db, dbws):
    wiki, col_id, child = await _wiki(client, db, dbws)
    await add_permissions(db, dbws["private"], {"type": "user_permission", "role": "read_and_write", "user_id": dbws["u2"]})
    await as_user(client, "kim@example.com")
    res = await call(client, "setPageVerification", {"pageId": child, "verified": True})
    assert res.status_code == 403 and res.json()["message"] == "소유자에 지정된 사람만 이 페이지를 검증할 수 있습니다."


async def test_non_wiki_page_needs_business_plan(client, db, dbws):
    pid = await _page(client, dbws["space"], dbws["private"], "규정")
    res = await call(client, "setPageVerification", {"pageId": pid, "verified": True})
    assert res.status_code == 403 and res.json()["message"] == "요금제를 업그레이드해야 검증 설정을 바꿀 수 있습니다."
    assert (await call(client, "setPageOwners", {"pageId": pid, "owners": [dbws["u1"]]})).status_code == 403
    await set_fields(db, "space", dbws["space"], plan_type="business")
    res = await call(client, "setPageVerification", {"pageId": pid, "verified": True, "expiry": now_ms() + DAY})
    assert res.status_code == 200, res.text
    v = (await get_record(db, "block", pid))["format"]["page_verification"]
    assert v["state"] == "verified" and v["owners"] == [dbws["u1"]] and v["user"] == dbws["u1"]
    # 소유자 바꾸기: 볼 수 없는 사람(비멤버)은 안 되고, 검증된 동안 빈 목록도 안 된다
    res = await call(client, "setPageOwners", {"pageId": pid, "owners": [dbws["u4"]]})
    assert res.status_code == 400
    assert (await call(client, "setPageOwners", {"pageId": pid, "owners": []})).status_code == 400
    res = await call(client, "setPageOwners", {"pageId": pid, "owners": [dbws["u1"], dbws["u2"], dbws["u2"]]})
    assert res.status_code == 200
    v = (await get_record(db, "block", pid))["format"]["page_verification"]
    assert v["owners"] == [dbws["u1"], dbws["u2"]] and v["state"] == "verified"


async def test_client_cannot_forge_verification(client, db, dbws):
    await set_fields(db, "space", dbws["space"], plan_type="business")
    wiki, col_id, child = await _wiki(client, db, dbws)
    sid = dbws["space"]
    forged = {"state": "verified", "user": dbws["u1"], "verified_time": now_ms(), "expiry_time": None}
    # 기존 페이지의 page_verification
    pid = await _page(client, sid, dbws["private"], "위조")
    r = await apply(client, tx(op("block", pid, ["format"], "update", {"page_verification": forged}, space_id=sid)))
    assert r.status_code == 403
    # 위키 행의 검증 속성, 그리고 아무 속성에나 넣은 vr 아톰
    r = await apply(client, tx(op("block", child, ["properties", VERIFICATION_PROP], "set", [["‣", [["vr", forged]]]], space_id=sid)))
    assert r.status_code == 403
    r = await apply(client, tx(op("block", pid, ["properties", "abcd"], "set", [["‣", [["vr", forged]]]], space_id=sid)))
    assert r.status_code == 403
    # 다른 속성(소유자)은 고칠 수 있다
    r = await apply(client, tx(op("block", child, ["properties", OWNER_PROP], "set", [["‣", [["u", dbws["u2"]]]]], space_id=sid)))
    assert r.status_code == 200
    # 새로 만든 블록은 검증을 잃는다
    nid = new_id()
    r = await apply(client, tx(
        op("block", nid, [], "set", {"id": nid, "type": "page", "properties": {"title": text("복사본"), "x": [["‣", [["vr", forged]]]]},
                                     "format": {"page_verification": forged}, "parent_id": dbws["private"],
                                     "parent_table": "block", "alive": True, "space_id": sid}, space_id=sid),
        op("block", dbws["private"], ["content"], "listAfter", {"id": nid}, space_id=sid),
    ))
    assert r.status_code == 200, r.text
    copy = await get_record(db, "block", nid)
    assert "page_verification" not in (copy.get("format") or {}) and "x" not in copy["properties"]


async def test_expiry_notifies_owners(client, db, dbws):
    wiki, col_id, child = await _wiki(client, db, dbws)
    exp = now_ms() + DAY
    assert (await call(client, "setPageVerification", {"pageId": child, "verified": True, "expiry": exp})).status_code == 200
    # 아직 만료 전: 보내지 않는다
    assert await fire_verification_expiry(db, {"pageId": child, "expiry": exp}) == 0
    # 만료된 상태로 바꾸고 그 만료 시각의 작업이 돌면 소유자에게
    row = await get_record(db, "block", child)
    past = now_ms() - 1000
    value = row["properties"][VERIFICATION_PROP][0][1][0][1]
    row["properties"][VERIFICATION_PROP] = [["‣", [["vr", {**value, "expiry_time": past}]]]]
    await set_fields(db, "block", child, properties=row["properties"])
    assert await fire_verification_expiry(db, {"pageId": child, "expiry": exp}) == 0  # 다른 만료 시각(다시 검증됨)
    assert await fire_verification_expiry(db, {"pageId": child, "expiry": past}) == 1
    notes = await notifications_of(db, dbws["u1"], dbws["space"])
    n = next(x for x in notes if x["type"] == "verification_expired")
    assert n["navigable_block_id"] == child and n["activity"]["kind"] == "wiki" and n["activity"]["expiry_time"] == past


async def test_get_verified_pages(client, db, dbws):
    wiki, col_id, child = await _wiki(client, db, dbws)
    second = await _page(client, dbws["space"], wiki, "배포 절차")
    for pid in (child, second):
        assert (await call(client, "setPageVerification", {"pageId": pid, "verified": True})).status_code == 200
    data = (await call(client, "getVerifiedPages", {"spaceId": dbws["space"]})).json()
    assert {p["title"] for p in data["pages"]} == {"온보딩", "배포 절차"} and all(p["wiki"] for p in data["pages"])
    assert data["pages"][0]["owners"] == [dbws["u1"]] and dbws["u1"] in data["recordMap"]["lit_user"]
    data = (await call(client, "getVerifiedPages", {"spaceId": dbws["space"], "query": "배포"})).json()
    assert [p["pageId"] for p in data["pages"]] == [second]
    assert (await call(client, "getVerifiedPages", {"spaceId": dbws["space"], "status": "expired"})).json()["pages"] == []
    # 개인 페이지 아래라 다른 멤버에게는 보이지 않는다
    await as_user(client, "kim@example.com")
    assert (await call(client, "getVerifiedPages", {"spaceId": dbws["space"]})).json()["pages"] == []
    # 멤버가 아니면 거절
    await as_user(client, "park@example.com")
    assert (await call(client, "getVerifiedPages", {"spaceId": dbws["space"]})).status_code == 403
