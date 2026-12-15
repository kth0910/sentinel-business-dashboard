"""데이터베이스 자동화·반복 템플릿·버튼 서버 단계(원본 api/modules/automations.ts, automations/engine.ts)."""
import re

from sqlalchemy.ext.asyncio import async_sessionmaker

from app.automations.engine import RECURRENCE_KIND, job_key, window_key
from app.notifications.notify import notifications_of
from app.notifications.scheduler import get_job, list_jobs, run_due_jobs
from app.records.store import children_of, get_record, new_id
from tests.db_fixtures import add_permissions, create_database, dbws, set_fields, text  # noqa: F401  (dbws 픽스처)
from tests.members_fixtures import as_user, call, hooks, mws  # noqa: F401  (mws·hooks 픽스처)
from tests.test_apply_changes import apply, op, tx

SCHEMA = {
    "title": {"name": "이름", "type": "title"},
    "status": {"name": "상태", "type": "select", "options": [{"id": "o1", "value": "할 일", "color": "gray"},
                                                            {"id": "o2", "value": "완료", "color": "green"}]},
    "note": {"name": "메모", "type": "text"},
    "owner": {"name": "담당자", "type": "person"},
}


def edit_rule(prop: str, value: str, *, when: str = "status", is_value: str = "완료") -> dict:
    """"상태가 완료가 되면 <prop>을 <value>로" 자동화."""
    return {
        "name": "완료 처리",
        "trigger": {"type": "event", "mode": "any", "events": [
            {"id": "ev1", "type": "property_edited", "property": when, "condition": {"op": "is", "values": [is_value]}}]},
        "actions": [{"id": "s1", "type": "edit_property",
                     "edits": [{"property": prop, "op": "set", "values": [{"type": "text", "text": value}]}]}],
    }


async def _db(client, ws, rows=({"title": "첫 행"},)) -> dict:
    return await create_database(client, ws["space"], ws["private"], schema=SCHEMA, rows=list(rows))


async def _save(client, col_id: str, automation: dict):
    return await call(client, "saveAutomation", {"collectionId": col_id, "automation": automation})


async def fire(test_engine, db, prefix: str) -> None:
    sf = async_sessionmaker(test_engine, expire_on_commit=False)
    for job in await list_jobs(db, prefix):
        await run_due_jobs(sf, now=job.run_at)


async def _set_status(client, space_id: str, row: str, value: str):
    r = await apply(client, tx(op("block", row, ["properties", "status"], "set", [[value]], space_id=space_id)))
    assert r.status_code == 200, r.text


async def test_get_and_save(client, db, dbws):
    d = await _db(client, dbws)
    res = await call(client, "getAutomations", {"collectionId": d["collection"]})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["automationIds"] == [] and body["canEdit"] is True and body["editProblem"] is None
    assert body["role"] == "editor" and body["webhooksAllowed"] is False
    res = await _save(client, d["collection"], edit_rule("note", "끝났어요"))
    assert res.status_code == 200, res.text
    aid = res.json()["automationId"]
    a = await get_record(db, "automation", aid)
    assert a["status"] == "active" and a["parent_id"] == d["collection"] and a["created_by_id"] == dbws["u1"]
    assert a["properties"]["name"] == "완료 처리" and a["scope"] == {"type": "collection"}
    assert res.json()["recordMap"]["automation"][aid]["value"]["value"]["id"] == aid
    res = await call(client, "getAutomations", {"collectionId": d["collection"]})
    assert res.json()["automationIds"] == [aid]
    assert dbws["u1"] in res.json()["recordMap"]["lit_user"]
    assert (await call(client, "getAutomations", {"collectionId": "없는-데이터베이스"})).status_code == 404


async def test_event_runs_as_creator(client, db, dbws, test_engine, hooks):
    d = await _db(client, dbws)
    aid = (await _save(client, d["collection"], edit_rule("note", "끝났어요"))).json()["automationId"]
    row = d["rows"][0]
    # 다른 값으로 바꾸면 조건이 맞지 않는다
    await _set_status(client, dbws["space"], row, "할 일")
    assert await get_job(db, window_key(row)) is not None
    await fire(test_engine, db, window_key(row))
    assert (await get_record(db, "block", row))["properties"].get("note") is None
    await _set_status(client, dbws["space"], row, "완료")
    await fire(test_engine, db, window_key(row))
    b = await get_record(db, "block", row)
    assert b["properties"]["note"] == [["끝났어요"]] and b["last_edited_by_id"] == dbws["u1"]
    # 자동화가 쓴 변경은 다시 자동화를 부르지 않는다
    assert await get_job(db, window_key(row)) is None
    a = await get_record(db, "automation", aid)
    assert a["run_count"] == 1 and a["last_run_time"]
    runs = (await call(client, "getAutomationRuns", {"automationId": aid})).json()["runs"]
    assert [r["status"] for r in runs] == ["success"] and runs[0]["page_id"] == row


async def test_net_change_only(client, db, dbws, test_engine, hooks):
    """창 안에서 바꿨다가 되돌리면 순변경이 없어 실행하지 않는다."""
    d = await _db(client, dbws)
    await _save(client, d["collection"], edit_rule("note", "끝났어요"))
    row = d["rows"][0]
    await _set_status(client, dbws["space"], row, "완료")
    r = await apply(client, tx(op("block", row, ["properties", "status"], "set", [], space_id=dbws["space"])))
    assert r.status_code == 200
    await fire(test_engine, db, window_key(row))
    assert (await get_record(db, "block", row))["properties"].get("note") is None


async def test_page_added_and_add_page(client, db, dbws, test_engine, hooks):
    """"페이지가 추가되면 다른 데이터베이스에 페이지 추가"(제목은 트리거 페이지 제목)."""
    d = await _db(client, dbws)
    other = await create_database(client, dbws["space"], dbws["private"], schema={"title": {"name": "이름", "type": "title"}})
    rule = {"name": "기록", "trigger": {"type": "event", "events": [{"type": "page_added"}]}, "actions": [
        {"id": "s1", "type": "add_page", "collection_id": other["collection"],
         "edits": [{"property": "title", "op": "set", "values": [{"type": "text", "text": "새 기록: "},
                                                                 {"type": "property", "property": "title"}]}]}]}
    assert (await _save(client, d["collection"], rule)).status_code == 200
    rid = new_id()
    r = await apply(client, tx(op("block", rid, [], "set", {
        "id": rid, "type": "page", "properties": {"title": text("회의")}, "parent_id": d["collection"],
        "parent_table": "collection", "alive": True, "space_id": dbws["space"]}, space_id=dbws["space"])))
    assert r.status_code == 200
    await fire(test_engine, db, window_key(rid))
    rows = [b for b in await children_of(db, "block", other["collection"]) if b.get("alive")]
    assert len(rows) == 1 and rows[0]["properties"]["title"] == [["새 기록: 회의"]]
    assert rows[0]["created_by_id"] == dbws["u1"]
    # 템플릿 행은 트리거하지 않는다
    tid = new_id()
    await apply(client, tx(op("block", tid, [], "set", {
        "id": tid, "type": "page", "properties": {"title": text("템플릿")}, "parent_id": d["collection"],
        "parent_table": "collection", "alive": True, "space_id": dbws["space"], "is_template": True},
        space_id=dbws["space"])))
    assert await get_job(db, window_key(tid)) is None


async def test_edit_pages_with_filter(client, db, dbws, test_engine, hooks):
    d = await _db(client, dbws, rows=[{"title": "가", "props": {"status": [["완료"]]}}, {"title": "나"}])
    rule = {"name": "정리", "trigger": {"type": "event", "events": [{"type": "property_edited", "property": "note"}]},
            "actions": [{"id": "s1", "type": "edit_pages", "collection_id": d["collection"],
                         "filter": {"operator": "and", "filters": [
                             {"property": "status", "filter": {"operator": "enum_is", "value": {"type": "exact", "value": "완료"}}}]},
                         "edits": [{"property": "owner", "op": "add", "values": [{"type": "context", "key": "actor"}]}]}]}
    assert (await _save(client, d["collection"], rule)).status_code == 200
    r = await apply(client, tx(op("block", d["rows"][1], ["properties", "note"], "set", [["바꿈"]], space_id=dbws["space"])))
    assert r.status_code == 200
    await fire(test_engine, db, window_key(d["rows"][1]))
    done = await get_record(db, "block", d["rows"][0])
    assert done["properties"]["owner"] == [["‣", [["u", dbws["u1"]]]]]
    assert (await get_record(db, "block", d["rows"][1]))["properties"].get("owner") is None


async def test_refused_steps(client, db, dbws):
    d = await _db(client, dbws)
    hook = {**edit_rule("note", "x"), "actions": [{"id": "w", "type": "webhook", "url": "https://example.com"}]}
    res = await _save(client, d["collection"], hook)
    assert res.status_code == 400 and res.json()["message"] == "웹훅 보내기는 아직 쓸 수 없습니다."
    formula = edit_rule("note", "x")
    formula["actions"][0]["edits"][0]["values"] = [{"type": "formula", "formula": "1 + 1"}]
    res = await _save(client, d["collection"], formula)
    assert res.status_code == 400 and res.json()["message"] == "수식과 변수는 아직 자동화에서 쓸 수 없습니다."
    # 멈춘 상태로는 덜 된 설정도 저장한다
    res = await _save(client, d["collection"], {"name": "초안", "status": "paused", "trigger": {"type": "event", "events": []},
                                                "actions": []})
    assert res.status_code == 200
    aid = res.json()["automationId"]
    res = await call(client, "setAutomationStatus", {"automationId": aid, "status": "active"})
    assert res.status_code == 400 and res.json()["message"] == "트리거를 추가하세요."
    relative = edit_rule("note", "x")
    relative["actions"] = [{"id": "s", "type": "edit_pages", "collection_id": d["collection"], "filter": {
        "operator": "and", "filters": [{"property": "status", "filter": {"operator": "enum_any", "value": []}}]},
        "edits": [{"property": "note", "op": "clear", "values": []}]}]
    res = await _save(client, d["collection"], relative)
    assert res.status_code == 400 and res.json()["message"] == "이 필터 조건은 자동화에서 아직 쓸 수 없습니다."


async def test_edit_permission(client, db, dbws):
    d = await _db(client, dbws)
    await add_permissions(db, d["block"], {"type": "user_permission", "role": "read_and_write", "user_id": dbws["u2"]})
    await as_user(client, "kim@example.com")
    body = (await call(client, "getAutomations", {"collectionId": d["collection"]})).json()
    assert body["canEdit"] is False and body["editProblem"] == "자동화를 편집하려면 이 데이터베이스의 전체 권한이 필요합니다."
    res = await _save(client, d["collection"], edit_rule("note", "x"))
    assert res.status_code == 403
    # 열 수 없는 사람에게는 없는 데이터베이스
    await as_user(client, "lee@example.com")
    assert (await call(client, "getAutomations", {"collectionId": d["collection"]})).status_code == 404


async def test_status_delete_duplicate(client, db, dbws):
    d = await _db(client, dbws)
    aid = (await _save(client, d["collection"], edit_rule("note", "x"))).json()["automationId"]
    res = await call(client, "setAutomationStatus", {"automationId": aid, "status": "paused"})
    assert res.status_code == 200 and (await get_record(db, "automation", aid))["status"] == "paused"
    res = await call(client, "duplicateAutomation", {"automationId": aid})
    assert res.status_code == 200
    copy = await get_record(db, "automation", res.json()["automationId"])
    assert copy["properties"]["name"] == "완료 처리 (1)" and copy["run_count"] == 0 and copy["id"] != aid
    res = await call(client, "deleteAutomation", {"automationId": aid})
    assert res.status_code == 200 and (await get_record(db, "automation", aid))["alive"] is False
    assert (await call(client, "getAutomations", {"collectionId": d["collection"]})).json()["automationIds"] == [copy["id"]]
    assert (await call(client, "deleteAutomation", {"automationId": aid})).status_code == 404


async def test_permission_loss_pauses(client, db, dbws, test_engine, hooks):
    """만든 사람이 전체 권한을 잃으면 그 권한으로 실행하지 않고 멈춘 뒤 알린다."""
    d = await _db(client, dbws)
    await add_permissions(db, d["block"], {"type": "user_permission", "role": "editor", "user_id": dbws["u2"]})
    await as_user(client, "kim@example.com")
    aid = (await _save(client, d["collection"], edit_rule("note", "끝났어요"))).json()["automationId"]
    blk = await get_record(db, "block", d["block"])
    perms = [{**p, "role": "read_and_write"} if p.get("user_id") == dbws["u2"] else p for p in blk["permissions"]]
    await set_fields(db, "block", d["block"], permissions=perms)
    await as_user(client, "hong@example.com")
    await _set_status(client, dbws["space"], d["rows"][0], "완료")
    await fire(test_engine, db, window_key(d["rows"][0]))
    assert (await get_record(db, "block", d["rows"][0]))["properties"].get("note") is None
    a = await get_record(db, "automation", aid)
    assert a["status"] == "paused" and a["paused_reason"] == "permission"
    notes = await notifications_of(db, dbws["u2"], dbws["space"])
    assert notes and notes[0]["type"] == "automation" and notes[0]["activity"]["kind"] == "paused"
    runs = (await call(client, "getAutomationRuns", {"automationId": aid})).json()["runs"]
    assert runs[0]["status"] == "error"


async def test_notify_step(client, db, dbws, test_engine, hooks):
    d = await _db(client, dbws)
    rule = {"name": "알림", "trigger": {"type": "event", "events": [{"type": "property_edited", "property": "status"}]},
            "actions": [{"id": "n1", "type": "notify", "target": {"type": "users", "user_ids": [dbws["u2"], dbws["u3"]]},
                         "message": [{"type": "text", "text": "상태가 바뀜: "}, {"type": "property", "property": "title"}]}]}
    assert (await _save(client, d["collection"], rule)).status_code == 200
    # u2만 데이터베이스를 열 수 있다(개인 페이지 아래)
    await add_permissions(db, d["block"], {"type": "user_permission", "role": "reader", "user_id": dbws["u2"]})
    await _set_status(client, dbws["space"], d["rows"][0], "완료")
    await fire(test_engine, db, window_key(d["rows"][0]))
    [n] = await notifications_of(db, dbws["u2"], dbws["space"])
    assert n["type"] == "automation" and n["activity"]["message"] == "상태가 바뀜: 첫 행"
    assert n["navigable_block_id"] == d["rows"][0]
    assert await notifications_of(db, dbws["u3"], dbws["space"]) == []


async def test_recurrence_trigger(client, db, dbws, test_engine, hooks):
    d = await _db(client, dbws)
    rule = {"name": "매일 기록", "trigger": {"type": "recurrence", "recurrence": {
        "frequency": "day", "interval": 1, "start": "2026-01-01", "time": "09:00", "time_zone": "Asia/Seoul"}},
        "actions": [{"id": "s1", "type": "add_page", "collection_id": d["collection"],
                     "edits": [{"property": "title", "op": "set", "values": [{"type": "text", "text": "일지"}]}]}]}
    res = await _save(client, d["collection"], rule)
    assert res.status_code == 200, res.text
    aid = res.json()["automationId"]
    job = await get_job(db, job_key(aid))
    a = await get_record(db, "automation", aid)
    assert job and job.kind == RECURRENCE_KIND and a["next_run_time"] == job.run_at
    await run_due_jobs(async_sessionmaker(test_engine, expire_on_commit=False), now=job.run_at)
    titles = [b["properties"]["title"] for b in await children_of(db, "block", d["collection"]) if b.get("alive")]
    assert [["일지"]] in titles
    a = await get_record(db, "automation", aid)
    assert a["recurrence_runs"] == 1 and a["next_run_time"] == job.run_at + 86_400_000
    assert (await get_job(db, job_key(aid))).run_at == job.run_at + 86_400_000
    # 속성 바꾸기는 반복 트리거에서 쓸 수 없다
    bad = {**rule, "actions": edit_rule("note", "x")["actions"]}
    assert (await _save(client, d["collection"], bad)).json()["message"] == "대상을 고르세요."


async def test_template_recurrence(client, db, dbws, test_engine, hooks):
    d = await _db(client, dbws, rows=[{"title": "주간 회의", "template": True}])
    tpl = d["rows"][0]
    await set_fields(db, "collection", d["collection"], template_pages=[tpl])
    res = await call(client, "setTemplateRecurrence", {"templateId": tpl, "recurrence": {
        "frequency": "week", "interval": 1, "start": "2026-01-05", "weekdays": [1], "time_zone": "Asia/Seoul"}})
    assert res.status_code == 200, res.text
    aid = res.json()["automationId"]
    a = await get_record(db, "automation", aid)
    assert a["template_id"] == tpl and res.json()["nextRunTime"] == a["next_run_time"]
    job = await get_job(db, job_key(aid))
    await run_due_jobs(async_sessionmaker(test_engine, expire_on_commit=False), now=job.run_at)
    rows = [b for b in await children_of(db, "block", d["collection"]) if b.get("alive") and not b.get("is_template")]
    assert len(rows) == 1 and rows[0]["properties"]["title"] == [["주간 회의"]]
    # 반복 템플릿이 만든 행은 자동화를 부르지 않는다
    assert await get_job(db, window_key(rows[0]["id"])) is None
    res = await call(client, "setTemplateRecurrence", {"templateId": tpl, "recurrence": None})
    assert res.status_code == 200 and res.json() == {"automationId": None}
    assert (await get_record(db, "automation", aid))["alive"] is False and await get_job(db, job_key(aid)) is None
    res = await call(client, "setTemplateRecurrence", {"templateId": tpl, "recurrence": {"frequency": "day", "start": "x"}})
    assert res.status_code == 400 and res.json()["message"] == "필수 항목이 비어 있습니다."


async def test_template_recurrence_needs_full_access(client, db, dbws):
    """반복 템플릿을 켜는 것은 자동화를 만드는 일이라 전체 권한이 필요하다."""
    d = await _db(client, dbws, rows=[{"title": "주간 회의", "template": True}])
    tpl = d["rows"][0]
    await set_fields(db, "collection", d["collection"], template_pages=[tpl])
    await add_permissions(db, d["block"], {"type": "user_permission", "role": "read_and_write", "user_id": dbws["u2"]})
    await as_user(client, "kim@example.com")
    res = await call(client, "setTemplateRecurrence", {"templateId": tpl, "recurrence": {
        "frequency": "day", "interval": 1, "start": "2026-01-05", "time_zone": "Asia/Seoul"}})
    assert res.status_code == 403
    assert res.json()["message"] == "반복 템플릿을 만들려면 이 데이터베이스의 전체 권한이 필요합니다."


async def test_duplicate_database_copies_automations(client, db, dbws, test_engine, hooks):
    """복제한 데이터베이스는 원본의 자동화를 복제한 사람의 것으로 가져온다."""
    d = await _db(client, dbws)
    aid = (await _save(client, d["collection"], edit_rule("note", "끝났어요"))).json()["automationId"]
    res = await call(client, "duplicateBlock", {"blockId": d["block"]})
    assert res.status_code == 200, res.text
    nid = res.json()["blockId"]
    assert await get_job(db, f"automation-copy:{nid}") is not None
    await fire(test_engine, db, "automation-copy:")
    ncol = (await get_record(db, "block", nid))["collection_id"]
    copies = [a for a in await children_of(db, "automation", ncol) if a.get("alive")]
    assert len(copies) == 1
    c = copies[0]
    assert c["id"] != aid and c["created_by_id"] == dbws["u1"] and c["status"] == "active"
    assert c["properties"]["name"] == "완료 처리" and c["run_count"] == 0
    # 원본은 그대로
    assert (await get_record(db, "automation", aid))["parent_id"] == d["collection"]


async def _button(client, ws, steps: list, v: int = 2) -> str:
    bid = new_id()
    r = await apply(client, tx(
        op("block", bid, [], "set", {"id": bid, "type": "button", "properties": {"title": text("알리기")},
                                     "format": {"button_automation": {"trigger": "button_clicked", "v": v, "actions": steps}},
                                     "parent_id": ws["private"], "parent_table": "block", "alive": True,
                                     "space_id": ws["space"]}, space_id=ws["space"]),
        op("block", ws["private"], ["content"], "listAfter", {"id": bid}, space_id=ws["space"]),
    ))
    assert r.status_code == 200, r.text
    return bid


async def test_button_notify(client, db, dbws):
    await add_permissions(db, dbws["private"], {"type": "user_permission", "role": "reader", "user_id": dbws["u2"]})
    bid = await _button(client, dbws, [
        {"id": "n1", "type": "notify", "target": {"type": "users", "user_ids": [dbws["u2"], dbws["u3"]]},
         "message": [{"type": "text", "text": "확인해 주세요"}]},
        {"id": "w1", "type": "webhook", "url": "https://example.com"}])
    res = await call(client, "runButtonServerSteps", {"blockId": bid, "stepIds": ["n1"]})
    assert res.status_code == 200, res.text
    assert res.json() == {"ok": True, "results": [{"stepId": "n1", "ok": True}]}
    [n] = await notifications_of(db, dbws["u2"], dbws["space"])
    assert n["activity"]["button"] is True and n["activity"]["automation_name"] == "알리기"
    assert n["activity"]["message"] == "확인해 주세요" and n["navigable_block_id"] == dbws["private"]
    assert await notifications_of(db, dbws["u3"], dbws["space"]) == []  # 페이지를 열 수 없다
    res = await call(client, "runButtonServerSteps", {"blockId": bid, "stepIds": ["w1"]})
    assert res.json()["ok"] is False and res.json()["message"] == "웹훅 보내기는 아직 쓸 수 없습니다."
    # 읽기만 하는 사람은 버튼을 쓸 수 없다
    await as_user(client, "kim@example.com")
    assert (await call(client, "runButtonServerSteps", {"blockId": bid, "stepIds": ["n1"]})).status_code == 403


async def test_button_legacy_notify(client, db, dbws):
    await add_permissions(db, dbws["private"], {"type": "user_permission", "role": "reader", "user_id": dbws["u2"]})
    bid = await _button(client, dbws, [{"id": "n1", "type": "notify", "userIds": [dbws["u2"]], "message": "@today 회의"}], v=1)
    res = await call(client, "runButtonServerSteps", {"blockId": bid, "stepIds": ["n1"]})
    assert res.json()["ok"] is True
    [n] = await notifications_of(db, dbws["u2"], dbws["space"])
    assert n["activity"]["message"].endswith(" 회의") and n["activity"]["message"][:4].isdigit()


async def test_button_mail(client, db, dbws, monkeypatch):
    from sqlalchemy import update

    import app.automations.handlers as handlers
    from app.auth.models import User
    from app.auth.users import fill_company_job
    sent: list[dict] = []

    async def fake_send(**kw):
        sent.append(kw)
        return kw["to"]
    monkeypatch.setattr(handlers, "send_mail", fake_send)
    bid = await _button(client, dbws, [
        {"id": "m1", "type": "mail", "target": {"type": "users", "user_ids": [dbws["u2"], dbws["u3"]]},
         "subject": [{"type": "text", "text": "주간 보고 "}, {"type": "context", "key": "actor"}],
         "message": [{"type": "user", "id": dbws["u2"]}, {"type": "text", "text": " <확인> 부탁 "}, {"type": "context", "key": "today"}],
         "cc": {"user_ids": [], "dynamic": ["actor"]}, "bcc": {"user_ids": [dbws["u3"]]},
         "names": {dbws["u2"]: "김 팀장님", "bad id": "x", dbws["u3"]: "  "}}])
    # 사내 계정이 아니면(로컬 계정) 보낼 수 없다
    res = await call(client, "runButtonServerSteps", {"blockId": bid, "stepIds": ["m1"]})
    assert res.json()["ok"] is False and "사내 계정" in res.json()["message"] and not sent
    await db.execute(update(User).where(User.id == dbws["u1"]).values(auth_source="company", external_id="hong"))
    await db.commit()
    me = await db.get(User, dbws["u1"])
    await db.refresh(me)
    res = await call(client, "runButtonServerSteps", {"blockId": bid, "stepIds": ["m1"]})
    assert res.json() == {"ok": True, "results": [{"stepId": "m1", "ok": True}]}, res.text
    # 직급이 없으면 누른 사람은 이름만('@' 없이)
    assert sent.pop()["subject"] == f"주간 보고 {me.name}"
    await fill_company_job(db, me, "컨설팅팀", "수습사원")
    # 보내기 전 확인 창: 메일에서 부르는 이름(고친 이름 > 이름 직급), 겹치는 주소는 앞 칸에만, 보내지는 않는다
    pv = (await call(client, "previewButtonMail", {"blockId": bid, "stepId": "m1"})).json()
    assert pv["ok"] is True and len(pv["to"]) == 2 and pv["to"][0] == "김 팀장님", pv
    assert pv["cc"] == [f"{me.name} 수습사원"] and pv["bcc"] == [] and not sent
    assert pv["subject"] == f"주간 보고 {me.name} 수습사원"
    assert (await call(client, "previewButtonMail", {"blockId": bid, "stepId": "nope"})).json()["ok"] is False
    res = await call(client, "runButtonServerSteps", {"blockId": bid, "stepIds": ["m1"]})
    assert res.json()["ok"] is True, res.text
    [m] = sent
    # 보내는 사람은 누른 사람, 받는 사람은 페이지 권한과 상관없이 고른 사람 모두, 메시지는 이스케이프하고 페이지 내용을 붙인다
    assert m["sender_id"] == "hong" and m["to"] == ["kim@example.com", "lee@example.com"] and m["subject"] == f"주간 보고 {me.name} 수습사원"
    # 참조는 누른 사람, 숨은참조는 받는 사람과 겹치면 빠진다
    assert m["cc"] == [me.email] and m["bcc"] == []
    # 이 메일에서 고친 이름(빈 이름·잘못된 ID는 저장 때 빠짐)
    assert "김 팀장님 &lt;확인&gt; 부탁" in m["html"]
    # 메일의 날짜는 20261203 꼴
    assert re.search(r"부탁 \d{8}\D", m["html"]) and not re.search(r"부탁 \d{4}-", m["html"]) and '<article class="page"' in m["html"]
    # 카드 틀(표 + bgcolor, Outlook용) 위에 제목, 페이지의 <style>은 남지 않는다
    assert 'bgcolor="#ffffff"' in m["html"] and f"주간 보고 {me.name} 수습사원</div>" in m["html"] and "<style" not in m["html"]
    # 확인 창에서 이번 한 번만 고친 제목·메시지(재보고): 제목 줄바꿈은 한 줄로, 빈 제목은 설정한 제목, 버튼 설정은 그대로
    sent.clear()
    for given, want in (("주간 보고\n재보고(1차) 件", "주간 보고 재보고(1차) 件"), ("  ", f"주간 보고 {me.name} 수습사원")):
        res = await call(client, "runButtonServerSteps", {"blockId": bid, "stepIds": ["m1"], "edits": {"m1": {"subject": given, "message": "<수정> 다시 보냅니다"}}})
        assert res.json()["ok"] is True, res.text
        m = sent.pop()
        assert m["subject"] == want and "&lt;수정&gt; 다시 보냅니다" in m["html"] and "부탁" not in m["html"]
    pv = (await call(client, "previewButtonMail", {"blockId": bid, "stepId": "m1"})).json()
    assert pv["subject"] == f"주간 보고 {me.name} 수습사원" and "김 팀장님 <확인> 부탁" in pv["body"]
    # 이름이 이미 직급으로 끝나면(이름을 '사장님'으로 바꾼 사장님) 직급을 또 붙이지 않는다
    await fill_company_job(db, me, None, me.name[-2:])
    pv = (await call(client, "previewButtonMail", {"blockId": bid, "stepId": "m1"})).json()
    assert pv["subject"] == f"주간 보고 {me.name}", pv


async def test_mail_rejected_in_automation(client, dbws):
    d = await _db(client, dbws)
    rule = {**edit_rule("note", "x"), "actions": [{"id": "m1", "type": "mail", "target": {"type": "users", "user_ids": [dbws["u2"]]},
                                                  "subject": [{"type": "text", "text": "a"}], "message": []}]}
    res = await _save(client, d["collection"], rule)
    assert res.status_code == 400 and "버튼에서만" in res.text


def test_tab_align_only_text_colons():
    from app.automations.handlers import tab_align
    doc = ('<html><head><style>p{margin:0}</style></head><body>'
           '<p style="margin:0"><b>■ 구인 사이트</b>    : <a href="https://x.kr">https://x.kr</a></p>'
           '<p>엔지니어&nbsp;&nbsp; :  해당자 없음</p><p>시각:10</p></body></html>')
    out = tab_align(doc)
    tab = '<span style="white-space:pre;mso-tab-count:1">\t</span>:'
    assert out.count(tab) == 2  # 공백 뒤 콜론만, 붙은 콜론("시각:10")·태그 속 콜론(style, href)은 그대로
    assert '<b>■ 구인 사이트</b>' + tab + ' <a href="https://x.kr">' in out and "엔지니어" + tab in out
    assert "<p>시각:10</p>" in out and "<style>p{margin:0}</style>" in out
    assert '<body><div style="tab-size:7em;' in out and out.endswith("</div></body></html>")
    assert tab_align("<p>a : b</p>") == "<p>a : b</p>"  # body 없으면 손대지 않음
