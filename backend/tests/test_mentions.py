import pytest

from app.records.serverwrite import ServerWrite
from app.records.store import new_id, now_ms
from tests.db_fixtures import add_permissions, dbws, set_fields  # noqa: F401
from tests.members_fixtures import as_user, call, hooks, mws  # noqa: F401
from tests.test_apply_changes import apply, op, tx
from tests.test_comment_notify import notes


async def save_title(client, b, s, rt):
    res = await apply(client, tx(op("block", b, ["properties", "title"], "set", rt, space_id=s)))
    assert res.status_code == 200, res.text


async def mentions(client, b, **body) -> int:
    res = await call(client, "notifyMentions", {"blockId": b, **body})
    assert res.status_code == 200, res.text
    return res.json()["notified"]


@pytest.fixture
async def mb(db, dbws):
    b = new_id()
    async with ServerWrite(db) as w:
        await w.save("block", {"id": b, "type": "text", "space_id": dbws["space"], "alive": True,
                               "parent_id": dbws["team_home"], "parent_table": "block"})
    return {**dbws, "B": b}


async def test_mention_notifies(client, db, mb, hooks):
    s, b, u2 = mb["space"], mb["B"], mb["u2"]
    await save_title(client, b, s, [["회의 "], ["‣", [["u", u2]]]])
    assert await mentions(client, b, userIds=[u2]) == 1
    [n] = await notes(db, u2)
    assert n["activity"] == {"page_id": mb["team_home"], "text": "회의 @김철수", "kind": "mention"}
    assert n["navigable_block_id"] == b


async def test_mentions_rules(client, db, mb):
    s, b, u1, u2 = mb["space"], mb["B"], mb["u1"], mb["u2"]
    await save_title(client, b, s, [["회의 "], ["‣", [["u", u2]]], ["‣", [["u", u1]]]])
    assert await mentions(client, b, userIds=[mb["u3"]]) == 0
    assert await mentions(client, b, userIds=[u1]) == 0
    hidden = new_id()
    async with ServerWrite(db) as w:
        await w.save("block", {"id": hidden, "type": "text", "space_id": s, "alive": True, "parent_id": mb["private"],
                               "parent_table": "block", "properties": {"title": [["‣", [["u", u2]]]]}})
    assert await mentions(client, hidden, userIds=[u2]) == 0
    await add_permissions(db, mb["private"], {"type": "user_permission", "user_id": u2, "role": "reader"})
    await as_user(client, "kim@example.com")
    assert (await call(client, "notifyMentions", {"blockId": hidden, "userIds": [u1]})).status_code == 403
    assert (await call(client, "notifyMentions", {"blockId": "없음"})).status_code == 404
    await call(client, "signOut")
    client.cookies.clear()
    assert (await call(client, "notifyMentions", {"blockId": b})).status_code == 401


async def test_mention_once_a_minute(client, db, mb):
    s, b, u2 = mb["space"], mb["B"], mb["u2"]
    await save_title(client, b, s, [["‣", [["u", u2]]]])
    assert await mentions(client, b, userIds=[u2]) == 1
    assert await mentions(client, b, userIds=[u2]) == 0
    [n] = await notes(db, u2)
    await set_fields(db, "notification", n["id"], created_time=now_ms() - 61_000)
    assert await mentions(client, b, userIds=[u2]) == 1


async def test_group_mention(client, db, mb):
    s, b = mb["space"], mb["B"]
    res = await call(client, "createGroup", {"spaceId": s, "name": "영업", "memberIds": [mb["u2"], mb["u3"], mb["u1"]]})
    g1 = res.json()["group"]["id"]
    await save_title(client, b, s, [["‣", [["g", g1, s]]]])
    assert await mentions(client, b, groupIds=[g1]) == 2
    for u in (mb["u2"], mb["u3"]):
        [n] = await notes(db, u)
        assert n["activity"]["kind"] == "group_mention" and n["activity"]["group_name"] == "영업"
    assert await mentions(client, b, groupIds=["없는그룹"]) == 0


async def test_mention_mail(client, db, mb, monkeypatch):
    """A가 B를 멘션하면 A의 하이웍스 아이디로 B에게 "A 님이 (페이지)에서 B 님을 멘션했습니다" + 페이지(멘션한 곳은 빨간 상자)."""
    from sqlalchemy import update

    import app.notifications.mentions as mentions_mod
    from app.auth.models import User
    sent: list[dict] = []

    async def fake_send(**kw):
        sent.append(kw)
        return kw["to"]
    monkeypatch.setattr(mentions_mod, "send_mail", fake_send)
    s, b, u2 = mb["space"], mb["B"], mb["u2"]
    await save_title(client, b, s, [["확인 부탁 "], ["‣", [["u", u2]]]])
    # 사내 계정이 아니면 알림만 가고 메일은 없다
    assert await mentions(client, b, userIds=[u2]) == 1 and not sent
    await db.execute(update(User).where(User.id == mb["u1"]).values(auth_source="company", external_id="hong"))
    await db.commit()
    other = new_id()
    async with ServerWrite(db) as w:
        await w.save("block", {"id": other, "type": "text", "space_id": s, "alive": True, "parent_id": mb["team_home"],
                               "parent_table": "block", "properties": {"title": [["다른 줄 "], ["‣", [["u", u2]]]]}})
    from app.records.store import get_record
    home = await get_record(db, "block", mb["team_home"])
    await set_fields(db, "block", mb["team_home"], content=[*(home.get("content") or []), b, other])
    assert await mentions(client, other, userIds=[u2]) == 1
    [m] = sent
    assert m["sender_id"] == "hong" and m["to"] == ["kim@example.com"]
    assert m["subject"].startswith("홍길동 님이 ") and m["subject"].endswith("에서 김철수 님을 멘션했습니다"), m["subject"]
    html = m["html"]
    # 페이지 내용이 들어가고, 멘션한 블록(다른 줄)만 빨간 상자
    assert "확인 부탁" in html and "다른 줄" in html
    box = html.index("border: 2px solid #e03e3e")  # css_inline이 띄어 쓴다
    assert html.index("다른 줄") > box > html.index("확인 부탁") and html.count("#e03e3e") == 1
    # 메일이 실패해도 알림은 간다
    async def broken(**kw):
        raise RuntimeError("메일 서버 없음")
    monkeypatch.setattr(mentions_mod, "send_mail", broken)
    third = new_id()
    async with ServerWrite(db) as w:
        await w.save("block", {"id": third, "type": "text", "space_id": s, "alive": True, "parent_id": mb["team_home"],
                               "parent_table": "block", "properties": {"title": [["‣", [["u", u2]]]]}})
    assert await mentions(client, third, userIds=[u2]) == 1
