"""SSRF를 막는 외부 주소 가져오기(원본 apps/server/src/safefetch.ts).

링크 미리보기는 사용자가 준 주소를 서버가 가져오므로, 서버를 사내 망·클라우드 메타데이터 탐색기로 쓰지 못하게 한다.

- http(s)만, 주소 안 계정 정보 거절, 포트는 80·443·1024 이상만, `localhost`·`*.local`·`*.internal` 이름 거절.
- 호스트가 IP 표기(정수·16진·짧은 IPv4 표기 포함)면 바로 검사한다.
- 이름은 연결할 때 한 번 풀고, **풀린 모든 주소**가 공인 주소일 때만 **검사한 그 주소로** 연결한다(DNS 리바인딩 차단).
  httpcore의 연결 풀에 그렇게 하는 네트워크 백엔드(`GuardedBackend`)를 끼운다. TLS 인증서·SNI는 httpcore가 원래
  호스트 이름으로 확인한다.
- 리디렉션은 직접 따라가며 매번 `assert_fetchable_url`로 다시 검사한다(5번까지).
- 전체 시간 6초, 본문 1MB에서 자른다. 압축을 받지 않는다(`accept-encoding: identity`, 압축 폭탄 차단).
- 연결 풀은 가져오기마다 새로 만들고 닫는다(다른 요청의 연결을 재사용하지 않음). 환경 변수의 프록시는 쓰지 않는다.
"""
import asyncio
import functools
import ipaddress
import re
import socket
import urllib.parse
from collections.abc import Awaitable, Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import httpcore

from app.config import get_settings

CANNOT_CONNECT = "주소에 연결할 수 없습니다."
ONLY_HTTP = "http(s) 주소만 가져올 수 있습니다."
NO_CREDENTIALS = "계정 정보가 들어 있는 주소는 가져올 수 없습니다."
BAD_PORT = "허용하지 않는 포트입니다."
TOO_MANY_REDIRECTS = "리디렉션이 너무 많습니다."
BAD_URL = "올바른 주소가 아닙니다."

USER_AGENT = "Mozilla/5.0 (compatible; SentinelWorkspaceBot/1.0)"
ACCEPT_LANGUAGE = "ko-KR,ko;q=0.9,en;q=0.8"
DEFAULT_ACCEPT = "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8"
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})


class FetchBlocked(Exception):
    """정책상 가져오지 않는 주소(메시지는 한국어). 네트워크 오류·시간 초과는 이 예외가 아니다."""


# 연결하면 안 되는 IPv4 대역: 현재 망·사설·CGNAT·루프백·링크 로컬(클라우드 메타데이터 169.254.169.254)·IETF 예약·
# 문서용·6to4 릴레이·벤치마크·멀티캐스트·예약·브로드캐스트
BLOCKED_V4 = [
    ipaddress.ip_network(n)
    for n in (
        "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16", "172.16.0.0/12",
        "192.0.0.0/24", "192.0.2.0/24", "192.31.196.0/24", "192.52.193.0/24", "192.88.99.0/24",
        "192.168.0.0/16", "192.175.48.0/24", "198.18.0.0/15",
        "198.51.100.0/24", "203.0.113.0/24", "224.0.0.0/4", "240.0.0.0/4", "255.255.255.255/32",
    )
]
# 연결하면 안 되는 IPv6 대역: 미지정·루프백·IPv4-mapped·IPv4 호환·NAT64·버리기·IETF 프로토콜(Teredo 포함)·문서용·
# 6to4(안에 사설 IPv4를 담을 수 있음)·고유 로컬·링크 로컬·옛 사이트 로컬·멀티캐스트.
# (IPv4-mapped·호환은 아래에서 먼저 안의 IPv4로 판단하고, 여기 남은 것은 그 밖의 경우를 막는다.)
BLOCKED_V6 = [
    ipaddress.ip_network(n)
    for n in (
        "::/128", "::1/128", "::ffff:0:0/96", "::/96", "64:ff9b::/96", "64:ff9b:1::/48", "100::/64",
        "2001::/23", "2001:db8::/32", "2002::/16", "fc00::/7", "fe80::/10", "fec0::/10", "ff00::/8",
    )
]
# 공인 유니캐스트 IPv6는 모두 2000::/3 안에 있다. 그 밖은 표에 없더라도 막는다.
_GLOBAL_V6 = ipaddress.ip_network("2000::/3")
_LOOPBACK_V4 = ipaddress.ip_network("127.0.0.0/8")
_LOOPBACK_V6 = ipaddress.ip_address("::1")
_V4_COMPAT = ipaddress.ip_network("::/96")

_HOST_CHARS_RE = re.compile(r"[a-z0-9_.-]+")
_NUMERIC_LABEL_RE = re.compile(r"\d+|0x[0-9a-f]*")
_BAD_CHARS_RE = re.compile(r"[\x00-\x20\x7f]")


def _parse_ip(ip: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    s = ip.strip()
    if s.startswith("[") and s.endswith("]"):
        s = s[1:-1]
    s = s.split("%", 1)[0]  # 영역 ID(fe80::1%eth0) 제거
    try:
        return ipaddress.ip_address(s)
    except ValueError:
        return None


def is_blocked_address(ip: str, *, allow_loopback: bool = False) -> bool:
    """연결하면 안 되는 주소인지(원본 isBlockedAddress). 해석할 수 없으면 참.

    IPv4-mapped(`::ffff:a.b.c.d`)·IPv4 호환(`::a.b.c.d`)은 안의 IPv4로 판단한다. `allow_loopback`은 개발용으로
    루프백(127.0.0.0/8, ::1)만 연다."""
    addr = _parse_ip(ip) if isinstance(ip, str) else None
    if addr is None:
        return True
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            addr = addr.ipv4_mapped
        elif addr in _V4_COMPAT and int(addr) > 1:
            addr = ipaddress.IPv4Address(int(addr) & 0xFFFFFFFF)
    if isinstance(addr, ipaddress.IPv4Address):
        if allow_loopback and addr in _LOOPBACK_V4:
            return False
        # 표에 더해, IANA 특수 목적 주소 표에서 공인이 아닌 것(표에 빠진 대역 보완)도 막는다
        return not addr.is_global or any(addr in n for n in BLOCKED_V4)
    if allow_loopback and addr == _LOOPBACK_V6:
        return False
    return not addr.is_global or addr not in _GLOBAL_V6 or any(addr in n for n in BLOCKED_V6)


def _numeric_ipv4(host: str) -> str | None:
    """정수(2130706433)·16진(0x7f000001)·8진(0177.0.0.1)·짧은 표기(127.1)까지 IPv4로 읽는다(브라우저·OS와 같게).

    마지막 칸이 숫자인데 IPv4로 읽을 수 없으면 올바른 주소가 아니다(WHATWG URL과 같음)."""
    last = host.rstrip(".").rsplit(".", 1)[-1]
    if not _NUMERIC_LABEL_RE.fullmatch(last):
        return None
    try:
        packed = socket.inet_aton(host.rstrip("."))
    except OSError:
        raise FetchBlocked(BAD_URL) from None
    return socket.inet_ntoa(packed)


def _ascii_host(hostname: str) -> str:
    """URL의 호스트를 연결에 쓰는 모양으로: IPv6는 압축 표기, 숫자 IPv4는 점 네 칸 표기, 이름은 IDNA(퓨니코드) 소문자."""
    if ":" in hostname:
        addr = _parse_ip(hostname)
        if addr is None or "%" in hostname:
            raise FetchBlocked(BAD_URL)
        return addr.compressed
    host = hostname.lower()
    v4 = _numeric_ipv4(host)
    if v4 is not None:
        return v4
    try:
        host = host.encode("idna").decode("ascii").lower()
    except UnicodeError:
        raise FetchBlocked(BAD_URL) from None
    # IDNA가 전각 숫자·전각 점(`０ｘ７ｆ。１`)을 ASCII로 바꾸므로 숫자 IPv4 표기를 한 번 더 본다
    v4 = _numeric_ipv4(host)
    if v4 is not None:
        return v4
    host = host.rstrip(".")
    if not host or not _HOST_CHARS_RE.fullmatch(host):
        raise FetchBlocked(BAD_URL)
    return host


def _is_internal_name(host: str) -> bool:
    return (
        host == "localhost" or host.endswith(".localhost") or host.endswith(".local") or host.endswith(".internal")
        or host in ("local", "internal")
    )


def assert_fetchable_url(raw: str, *, allow_loopback: bool = False) -> urllib.parse.SplitResult:
    """가져와도 되는 주소인지 이름을 풀기 전에 검사한다(원본 assertFetchableUrl). 아니면 FetchBlocked.

    이름이 가리키는 주소는 연결할 때 `GuardedBackend`가 검사한다."""
    s = raw.strip() if isinstance(raw, str) else ""
    try:
        parts = urllib.parse.urlsplit(s)
    except ValueError:
        raise FetchBlocked(BAD_URL) from None
    if parts.scheme.lower() not in ("http", "https"):
        raise FetchBlocked(ONLY_HTTP)
    if _BAD_CHARS_RE.search(s):
        raise FetchBlocked(BAD_URL)
    if "@" in parts.netloc or parts.username is not None or parts.password is not None:
        raise FetchBlocked(NO_CREDENTIALS)
    try:
        port = parts.port
    except ValueError:
        raise FetchBlocked(BAD_URL) from None
    if not parts.hostname:
        raise FetchBlocked(BAD_URL)
    if port is not None and not (port in (80, 443) or 1024 <= port <= 65535):
        raise FetchBlocked(BAD_PORT)
    host = _ascii_host(parts.hostname)
    if _is_internal_name(host):
        raise FetchBlocked(CANNOT_CONNECT)
    if _parse_ip(host) is not None and is_blocked_address(host, allow_loopback=allow_loopback):
        raise FetchBlocked(CANNOT_CONNECT)
    return parts


Resolver = Callable[[str, int], Awaitable[list[str]]]


# 미리보기 전용 이름 풀기 스레드. `getaddrinfo`는 취소할 수 없어 시간 초과로 기다림을 그만둬도 스레드는 끝날 때까지
# 잡혀 있다. 기본 executor(다른 `to_thread` 작업과 공유)를 막지 않도록 따로 두고 개수를 묶는다.
_DNS_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="link-dns")


async def default_resolver(host: str, port: int) -> list[str]:
    """시스템 이름 풀기(`getaddrinfo`)의 모든 주소. 풀리지 않으면 빈 목록."""
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.run_in_executor(
            _DNS_EXECUTOR, functools.partial(socket.getaddrinfo, host, port, type=socket.SOCK_STREAM)
        )
    except (socket.gaierror, UnicodeError):
        return []
    out: list[str] = []
    for info in infos:
        ip = str(info[4][0])
        if ip not in out:
            out.append(ip)
    return out


class GuardedBackend(httpcore.AsyncNetworkBackend):
    """연결할 때 이름을 한 번 풀어 모든 주소를 검사하고, 검사한 그 주소들로만(차례로) 연결하는 네트워크 백엔드."""

    def __init__(self, resolver: Resolver | None = None, *, allow_loopback: bool = False) -> None:
        self._resolver = resolver or default_resolver
        self._allow_loopback = allow_loopback
        self._inner = httpcore.AnyIOBackend()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        ips = [host] if _parse_ip(host) is not None else await self._resolver(host, port)
        if not ips or any(is_blocked_address(ip, allow_loopback=self._allow_loopback) for ip in ips):
            raise FetchBlocked(CANNOT_CONNECT)
        # 검사한 주소들만 차례로 시도한다(첫 주소가 IPv6인데 서버에 IPv6 경로가 없을 때 등). 다시 풀지 않는다
        last: Exception | None = None
        for ip in ips:
            try:
                return await self._inner.connect_tcp(
                    ip.split("%", 1)[0], port, timeout=timeout, local_address=local_address,
                    socket_options=socket_options,
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as e:
                last = e
        assert last is not None
        raise last

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        raise FetchBlocked(CANNOT_CONNECT)

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


@dataclass
class SafeResponse:
    url: str
    status: int
    content_type: str
    body: bytes


_PATH_SAFE = "/%!$&'()*+,;=:@-._~"
_QUERY_SAFE = _PATH_SAFE + "?"


def _request_parts(parts: urllib.parse.SplitResult) -> tuple[httpcore.URL, bytes]:
    """검사한 주소로 httpcore 요청 주소와 Host 헤더 값을 만든다(조각 `#…`은 보내지 않음)."""
    scheme = parts.scheme.lower()
    host = _ascii_host(parts.hostname or "")
    port = parts.port
    target = urllib.parse.quote(parts.path or "/", safe=_PATH_SAFE)
    if parts.query:
        target += "?" + urllib.parse.quote(parts.query, safe=_QUERY_SAFE)
    host_header = f"[{host}]" if ":" in host else host
    if port is not None and port != (443 if scheme == "https" else 80):
        host_header += f":{port}"
    url = httpcore.URL(scheme=scheme.encode(), host=host.encode("ascii"), port=port, target=target.encode("ascii"))
    return url, host_header.encode("ascii")


async def safe_fetch(
    raw: str,
    *,
    accept: str = DEFAULT_ACCEPT,
    max_bytes: int = 1024 * 1024,
    timeout: float = 6.0,
    max_redirects: int = 5,
    resolver: Resolver | None = None,
    allow_loopback: bool | None = None,
) -> SafeResponse:
    """외부 주소를 GET으로 가져온다(원본 safeFetch). 정책 위반은 FetchBlocked, 시간 초과는 TimeoutError,
    그 밖의 네트워크 오류는 httpcore 예외 그대로. 응답 상태가 4xx·5xx여도 응답을 돌려준다."""
    if allow_loopback is None:
        settings = get_settings()
        allow_loopback = settings.app_env == "development" and settings.link_fetch_allow_loopback
    backend = GuardedBackend(resolver, allow_loopback=allow_loopback)
    per_step = {"connect": timeout, "read": timeout, "write": timeout, "pool": timeout}
    url = raw.strip() if isinstance(raw, str) else ""
    async with asyncio.timeout(timeout):
        async with httpcore.AsyncConnectionPool(network_backend=backend, max_connections=1, retries=0) as pool:
            for _ in range(max_redirects + 1):
                parts = assert_fetchable_url(url, allow_loopback=allow_loopback)
                request_url, host_header = _request_parts(parts)
                headers = [
                    (b"Host", host_header),
                    (b"User-Agent", USER_AGENT.encode()),
                    (b"Accept", accept.encode("latin-1", "replace")),
                    (b"Accept-Language", ACCEPT_LANGUAGE.encode()),
                    (b"Accept-Encoding", b"identity"),
                ]
                async with pool.stream("GET", request_url, headers=headers, extensions={"timeout": per_step}) as resp:
                    location = _header(resp.headers, b"location")
                    if resp.status in REDIRECT_STATUSES and location:
                        url = urllib.parse.urljoin(url, location)
                        continue
                    body = bytearray()
                    async for chunk in resp.aiter_stream():
                        body += chunk
                        if len(body) >= max_bytes:
                            break
                    return SafeResponse(
                        url=url,
                        status=resp.status,
                        content_type=_header(resp.headers, b"content-type") or "",
                        body=bytes(body[:max_bytes]),
                    )
    raise FetchBlocked(TOO_MANY_REDIRECTS)


def _header(headers: list[tuple[bytes, bytes]], name: bytes) -> str | None:
    for k, v in headers:
        if k.lower() == name:
            return v.decode("utf-8", "replace").strip()
    return None
