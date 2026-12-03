"""하이웍스 메일 보내기(app/mail.py): 요청 형식과 응답 판정."""
import httpx
import pytest

import app.mail as mail
from app.config import get_settings


@pytest.fixture
def hiworks(monkeypatch):
    seen: list[httpx.Request] = []
    reply: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(reply.get("status", 200), json=reply["body"])
    real = httpx.AsyncClient
    monkeypatch.setattr(mail.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(get_settings(), "hiworks_office_token", "tok")
    return seen, reply


async def test_send_ok(hiworks):
    seen, reply = hiworks
    reply["body"] = {"code": "SUC", "message": "", "result": {"successList": ["a@x.com"], "dupList": [], "wrongList": []}}
    assert await mail.send_mail(sender_id="hong", to=["a@x.com", "b@x.com"], subject="", html="<p>x</p>") == ["a@x.com"]
    [r] = seen
    assert str(r.url) == "https://api.hiworks.com/office/v2/webmail/sendMail"
    assert r.headers["authorization"] == "Bearer tok"
    assert r.headers["content-type"].startswith("multipart/form-data")
    body = r.content.decode()
    for k, v in {"to": "a@x.com,b@x.com", "user_id": "hong", "subject": "(제목 없음)", "content": "<p>x</p>", "save_sent_mail": "Y"}.items():
        assert f'name="{k}"\r\n\r\n{v}\r\n' in body
    assert 'name="cc"' not in body and 'name="bcc"' not in body  # 참조가 없으면 칸을 보내지 않는다
    await mail.send_mail(sender_id="hong", to=["a@x.com"], cc=["c@x.com", "d@x.com"], bcc=["e@x.com"], subject="s", html="x")
    body = seen[-1].content.decode()
    assert 'name="cc"\r\n\r\nc@x.com,d@x.com\r\n' in body and 'name="bcc"\r\n\r\ne@x.com\r\n' in body


async def test_send_rejected(hiworks):
    _, reply = hiworks
    reply.update(status=401, body={"code": "ERR", "message": "invalid token"})
    with pytest.raises(mail.MailError, match="invalid token"):
        await mail.send_mail(sender_id="hong", to=["a@x.com"], subject="s", html="h")


async def test_no_token(monkeypatch):
    monkeypatch.setattr(get_settings(), "hiworks_office_token", None)
    with pytest.raises(mail.MailError, match="설정되지"):
        await mail.send_mail(sender_id="hong", to=["a@x.com"], subject="s", html="h")
