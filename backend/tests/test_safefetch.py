# SSRF를 막는 외부 주소 가져오기(원본 safefetch.ts 규칙): http(s)만, 계정 정보·위험한 포트·내부 이름 거절,
# 이름이 가리키는 모든 주소가 공인 주소여야 하고, 검사한 주소로 바로 연결하며, 리디렉션은 매번 다시 검사한다.
# 네트워크에 나가지 않는다: 127.0.0.1 응답기(link_fixtures)와 바꿔 끼운 이름 풀기 함수만 쓴다.
import pytest

from app.config import get_settings
from app.links.safefetch import (
    FetchBlocked,
    GuardedBackend,
    SafeResponse,
    assert_fetchable_url,
    is_blocked_address,
    safe_fetch,
)
from tests.link_fixtures import HANG, responder  # noqa: F401  (responder는 픽스처)

MB = 1024 * 1024


def fixed(*ips: str):
    """늘 같은 주소를 돌려주는 이름 풀기 함수(부른 이름을 기록)."""
    calls: list[tuple[str, int]] = []

    async def resolve(host: str, port: int) -> list[str]:
        calls.append((host, port))
        return list(ips)

    resolve.calls = calls  # type: ignore[attr-defined]
    return resolve


def test_blocked_addresses():
    for ip in (
        "127.0.0.1", "10.1.2.3", "172.16.0.1", "192.168.0.1", "169.254.169.254", "100.64.0.1", "0.0.0.0",
        "224.0.0.1", "::1", "fe80::1%eth0", "fc00::1", "::ffff:127.0.0.1", "::ffff:7f00:1", "64:ff9b::a00:1",
        "2002:7f00:1::", "not-an-ip", "", "[::1]", "255.255.255.255", "198.18.0.1", "::", "ff02::1",
        # 표 보조(공인이 아닌 특수 목적 주소)와 따로 넣은 대역
        "3fff::1", "192.31.196.1", "192.52.193.1", "192.175.48.1",
    ):
        assert is_blocked_address(ip), ip
    for ip in ("93.184.216.34", "2606:4700::1111", "8.8.8.8", "::ffff:93.184.216.34"):
        assert not is_blocked_address(ip), ip
    # 개발용 루프백 허용은 루프백만 연다
    assert not is_blocked_address("127.0.0.1", allow_loopback=True)
    assert not is_blocked_address("::1", allow_loopback=True)
    assert not is_blocked_address("::ffff:127.0.0.1", allow_loopback=True)
    for ip in ("10.1.2.3", "169.254.169.254", "0.0.0.0", "fc00::1"):
        assert is_blocked_address(ip, allow_loopback=True), ip


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("ftp://x", "http(s) 주소만 가져올 수 있습니다."),
        ("javascript:alert(1)", "http(s) 주소만 가져올 수 있습니다."),
        ("file:///etc/passwd", "http(s) 주소만 가져올 수 있습니다."),
        ("http://user:pw@example.com", "계정 정보가 들어 있는 주소는 가져올 수 없습니다."),
        ("http://user@example.com/", "계정 정보가 들어 있는 주소는 가져올 수 없습니다."),
        ("http://example.com:22", "허용하지 않는 포트입니다."),
        ("http://example.com:0/", "허용하지 않는 포트입니다."),
        ("http://example.com:99999/", "올바른 주소가 아닙니다."),
        ("http://localhost/", "주소에 연결할 수 없습니다."),
        ("http://LOCALHOST./", "주소에 연결할 수 없습니다."),
        ("http://a.localhost/", "주소에 연결할 수 없습니다."),
        ("http://a.local/", "주소에 연결할 수 없습니다."),
        ("http://metadata.google.internal/", "주소에 연결할 수 없습니다."),
        ("http://2130706433/", "주소에 연결할 수 없습니다."),
        ("http://0x7f000001/", "주소에 연결할 수 없습니다."),
        ("http://127.1/", "주소에 연결할 수 없습니다."),
        ("http://0177.0.0.1/", "주소에 연결할 수 없습니다."),
        ("http://[::1]/", "주소에 연결할 수 없습니다."),
        # 전각 숫자·전각 점은 IDNA가 ASCII로 바꾼 뒤에도 숫자 IPv4로 본다
        ("http://０ｘ７ｆ。１/", "주소에 연결할 수 없습니다."),
        ("http://１２７。０。０。１/", "주소에 연결할 수 없습니다."),
        ("http://１０．０．０．１/", "주소에 연결할 수 없습니다."),
        ("http://[::ffff:169.254.169.254]/", "주소에 연결할 수 없습니다."),
        ("http://169.254.169.254/latest/meta-data", "주소에 연결할 수 없습니다."),
        ("http:///nohost", "올바른 주소가 아닙니다."),
        ("http://exa mple.com/", "올바른 주소가 아닙니다."),
        ("http://1.2.3.999/", "올바른 주소가 아닙니다."),
        ("", "http(s) 주소만 가져올 수 있습니다."),
    ],
)
def test_url_rules(url, message):
    with pytest.raises(FetchBlocked) as e:
        assert_fetchable_url(url)
    assert str(e.value) == message


def test_url_rules_pass():
    for url in ("https://example.com/", "http://example.com:8080/", "HTTPS://Example.COM/a?b=1", "http://93.184.216.34/",
                "https://한국.example/"):
        parts = assert_fetchable_url(url)
        assert parts.scheme in ("http", "https")
    # 개발용 루프백 허용이면 127.0.0.1은 통과하지만 localhost 이름과 사설 주소는 여전히 막힌다
    assert assert_fetchable_url("http://127.0.0.1:8000/", allow_loopback=True).hostname == "127.0.0.1"
    with pytest.raises(FetchBlocked):
        assert_fetchable_url("http://localhost:8000/", allow_loopback=True)
    with pytest.raises(FetchBlocked):
        assert_fetchable_url("http://10.0.0.1/", allow_loopback=True)


async def test_name_resolving_to_private(responder):
    # 이름이 가리키는 주소 중 하나라도 막혀 있으면 연결하지 않는다
    resolve = fixed("93.184.216.34", "10.0.0.1")
    with pytest.raises(FetchBlocked) as e:
        await safe_fetch("http://example.test/", resolver=resolve, allow_loopback=False)
    assert str(e.value) == "주소에 연결할 수 없습니다."
    assert resolve.calls == [("example.test", 80)]
    # 주소가 하나도 없어도 막는다
    with pytest.raises(FetchBlocked):
        await safe_fetch("https://example.test/", resolver=fixed(), allow_loopback=False)
    # 루프백으로 풀리는 이름도 (허용하지 않으면) 막는다
    with pytest.raises(FetchBlocked):
        await safe_fetch(f"http://example.test:{responder.port}/", resolver=fixed("127.0.0.1"), allow_loopback=False)
    assert responder.requests == []
    # 유닉스 소켓 연결은 늘 거절한다
    with pytest.raises(FetchBlocked):
        await GuardedBackend(fixed("93.184.216.34")).connect_unix_socket("/var/run/docker.sock")


async def test_fetch_and_limits(responder):
    responder.html("/big", b"<html>" + b"a" * (2 * MB))
    res = await safe_fetch(responder.url("/big"), allow_loopback=True)
    assert isinstance(res, SafeResponse)
    assert res.status == 200
    assert len(res.body) == MB
    assert res.content_type == "text/html; charset=utf-8"
    assert res.url == responder.url("/big")
    # 요청 헤더(원본과 같음)
    seen = responder.requests[-1]
    assert seen.method == "GET"
    assert seen.headers["user-agent"] == "Mozilla/5.0 (compatible; SentinelWorkspaceBot/1.0)"
    assert seen.headers["accept-language"] == "ko-KR,ko;q=0.9,en;q=0.8"
    assert seen.headers["accept-encoding"] == "identity"
    assert seen.headers["accept"].startswith("text/html")
    # 작은 상한
    res = await safe_fetch(responder.url("/big"), allow_loopback=True, max_bytes=10)
    assert res.body == b"<html>aaaa"
    # 404도 응답으로 돌려준다
    res = await safe_fetch(responder.url("/missing"), allow_loopback=True)
    assert res.status == 404
    # 응답하지 않는 서버는 전체 시간 상한에서 끊긴다
    responder.routes["/hang"] = HANG
    with pytest.raises(Exception) as e:
        await safe_fetch(responder.url("/hang"), allow_loopback=True, timeout=0.5)
    assert not isinstance(e.value, FetchBlocked)
    assert isinstance(e.value, TimeoutError)


async def test_redirect_to_private(responder):
    # 공인 → 사설(메타데이터) 리디렉션은 루프백 허용이어도 막힌다
    responder.redirect("/meta", "http://169.254.169.254/latest/meta-data")
    with pytest.raises(FetchBlocked) as e:
        await safe_fetch(responder.url("/meta"), allow_loopback=True)
    assert str(e.value) == "주소에 연결할 수 없습니다."
    responder.redirect("/creds", "http://user:pw@example.com/")
    with pytest.raises(FetchBlocked):
        await safe_fetch(responder.url("/creds"), allow_loopback=True)
    responder.redirect("/ftp", "ftp://example.com/")
    with pytest.raises(FetchBlocked):
        await safe_fetch(responder.url("/ftp"), allow_loopback=True)
    # 상대 주소는 현재 주소 기준으로 풀어 따라간다
    responder.redirect("/start", "/next", status=301)
    responder.html("/next", "<title>다음</title>")
    res = await safe_fetch(responder.url("/start"), allow_loopback=True)
    assert res.status == 200 and res.url == responder.url("/next")
    assert "다음" in res.body.decode()
    # 다섯 번까지는 따라가고 여섯 번째는 거절
    for i in range(6):
        responder.redirect(f"/r{i}", f"/r{i + 1}", status=307 if i % 2 else 302)
    responder.html("/r5", "끝")  # /r0 → … → /r5: 리디렉션 5번
    res = await safe_fetch(responder.url("/r0"), allow_loopback=True)
    assert res.status == 200 and res.url == responder.url("/r5")
    responder.redirect("/r5", "/r6")
    responder.html("/r6", "끝")  # 리디렉션 6번
    with pytest.raises(FetchBlocked) as e:
        await safe_fetch(responder.url("/r0"), allow_loopback=True)
    assert str(e.value) == "리디렉션이 너무 많습니다."


async def test_connects_to_checked_address(responder):
    responder.html("/", "<title>확인</title>")
    answers = [["127.0.0.1"]]
    calls: list[tuple[str, int]] = []

    async def changing(host: str, port: int) -> list[str]:
        # 처음에는 테스트 응답기, 그 뒤로는 사설 주소(DNS 리바인딩 흉내)
        calls.append((host, port))
        return answers[0] if len(calls) == 1 else ["10.0.0.1"]

    res = await safe_fetch(f"http://example.test:{responder.port}/", resolver=changing, allow_loopback=True)
    assert res.status == 200
    assert calls == [("example.test", responder.port)]  # 연결마다 한 번만 이름을 푼다
    seen = responder.requests[-1]
    assert seen.headers["host"] == f"example.test:{responder.port}"
    assert seen.target == "/"
    # 같은 이름을 다시 가져오면 다시 풀고(이번에는 사설 주소) 막는다
    with pytest.raises(FetchBlocked):
        await safe_fetch(f"http://example.test:{responder.port}/", resolver=changing, allow_loopback=True)
    # 검사한 주소들을 차례로 시도한다: 첫 주소(::1)에 받는 서버가 없으면 다음 주소(127.0.0.1)로
    both = fixed("::1", "127.0.0.1")
    res = await safe_fetch(f"http://example.test:{responder.port}/", resolver=both, allow_loopback=True)
    assert res.status == 200 and len(both.calls) == 1
    # 한글 이름은 퓨니코드로 풀고, 경로의 한글은 퍼센트 인코딩해 보낸다
    korean = fixed("127.0.0.1")
    res = await safe_fetch(f"http://한국.test:{responder.port}/보고서?q=값", resolver=korean, allow_loopback=True)
    assert korean.calls == [("xn--3e0b707e.test", responder.port)]
    assert responder.requests[-1].headers["host"] == f"xn--3e0b707e.test:{responder.port}"
    assert responder.requests[-1].target == "/%EB%B3%B4%EA%B3%A0%EC%84%9C?q=%EA%B0%92"


async def test_dev_loopback_only_in_development(monkeypatch, responder):
    responder.html("/", "ok")
    settings = get_settings()
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "link_fetch_allow_loopback", True)
    with pytest.raises(FetchBlocked):
        await safe_fetch(responder.url("/"))
    assert responder.requests == []
    # 개발이어도 설정을 켜지 않으면 막힌다
    monkeypatch.setattr(settings, "app_env", "development")
    monkeypatch.setattr(settings, "link_fetch_allow_loopback", False)
    with pytest.raises(FetchBlocked):
        await safe_fetch(responder.url("/"))
    # 개발 + 설정을 켜면 통한다
    monkeypatch.setattr(settings, "link_fetch_allow_loopback", True)
    res = await safe_fetch(responder.url("/"))
    assert res.status == 200 and res.body == b"ok"
