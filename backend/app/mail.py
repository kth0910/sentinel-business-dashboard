"""하이웍스 오피스 API로 메일 보내기(POST /office/v2/webmail/sendMail, form-data)."""

import logging

import httpx

from app.config import get_settings

log = logging.getLogger(__name__)


class MailError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


async def send_mail(*, sender_id: str, to: list[str], subject: str, html: str,
                    cc: list[str] | None = None, bcc: list[str] | None = None) -> list[str]:
    """`sender_id`(하이웍스 아이디) 이름으로 보낸다. 받은 주소 목록을 돌려준다. 실패하면 MailError(한국어)."""
    s = get_settings()
    if not s.hiworks_office_token:
        raise MailError("메일 발송이 설정되지 않았습니다. 관리자에게 문의하세요.")
    if s.mail_allow_only is not None:  # dev 서버: 허용한 주소에만
        allow = {e.strip().lower() for e in s.mail_allow_only.split(",") if e.strip()}
        to, cc, bcc = ([e for e in (v or []) if e.strip().lower() in allow] for v in (to, cc, bcc))
        if not to:
            raise MailError("이 서버에서는 허용된 주소로만 메일을 보낼 수 있습니다.")
    form = {"to": ",".join(to), "user_id": sender_id, "subject": subject or "(제목 없음)",
            "content": html, "save_sent_mail": "Y"}
    for k, v in (("cc", cc), ("bcc", bcc)):  # 참조·숨은참조(쉼표로 구분, 없으면 안 보냄)
        if v:
            form[k] = ",".join(v)
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            res = await client.post(f"{s.hiworks_api_url.rstrip('/')}/office/v2/webmail/sendMail",
                                    # 하이웍스는 multipart/form-data만 받는다(urlencoded면 "content-type 오류")
                                    files={k: (None, v) for k, v in form.items()}, headers={"Authorization": f"Bearer {s.hiworks_office_token}"})
        body = res.json()
    except (httpx.HTTPError, ValueError) as e:
        log.warning("hiworks sendMail failed: %r", e)
        raise MailError("메일 서버에 연결하지 못했습니다. 잠시 뒤 다시 시도하세요.") from None
    result = body.get("result") if isinstance(body, dict) and isinstance(body.get("result"), dict) else {}
    sent = [str(x) for x in result.get("successList") or []]
    if res.status_code != 200 or body.get("code") != "SUC" or not sent:
        log.warning("hiworks sendMail rejected: status=%s body=%s", res.status_code, str(body)[:500])
        detail = body.get("message") if isinstance(body, dict) and isinstance(body.get("message"), str) else ""
        raise MailError(f"메일을 보내지 못했습니다{': ' + detail if detail else '.'}")
    return sent
