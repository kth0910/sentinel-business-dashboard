"""링크 가져오기 테스트 도우미(수집 대상 아님): 127.0.0.1에 띄우는 작은 HTTP 응답기.

테스트는 외부 네트워크에 나가지 않는다. 응답기는 요청마다 연결을 닫고(`Connection: close`), 받은 요청을 기록한다.
"""
import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field

import pytest

# 경로 → (상태, 헤더, 본문) 또는 HANG(응답하지 않음)
HANG = object()
Route = tuple[int, dict[str, str], bytes]


@dataclass
class Seen:
    method: str
    target: str
    headers: dict[str, str]


@dataclass
class Responder:
    routes: dict[str, Route | object | Callable[[Seen], Route]] = field(default_factory=dict)
    requests: list[Seen] = field(default_factory=list)
    port: int = 0

    async def start(self) -> None:
        self._stop = asyncio.Event()
        self._writers: set[asyncio.StreamWriter] = set()
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        self._stop.set()
        self._server.close()
        for w in list(self._writers):
            w.close()
        await self._server.wait_closed()

    def url(self, path: str = "/") -> str:
        return f"http://127.0.0.1:{self.port}{path}"

    def html(self, path: str, body: str | bytes, content_type: str = "text/html; charset=utf-8") -> None:
        data = body.encode() if isinstance(body, str) else body
        self.routes[path] = (200, {"Content-Type": content_type}, data)

    def redirect(self, path: str, location: str, status: int = 302) -> None:
        self.routes[path] = (status, {"Location": location}, b"")

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._writers.add(writer)
        try:
            line = await reader.readline()
            if not line:
                return
            method, target, _ = line.decode("latin-1").split(" ", 2)
            headers: dict[str, str] = {}
            while True:
                h = await reader.readline()
                if h in (b"\r\n", b"\n", b""):
                    break
                k, v = h.decode("latin-1").split(":", 1)
                headers[k.strip().lower()] = v.strip()
            seen = Seen(method, target, headers)
            self.requests.append(seen)
            route = self.routes.get(target, self.routes.get(target.split("?", 1)[0]))
            if route is HANG:
                await self._stop.wait()
                return
            if callable(route):
                route = route(seen)
            status, extra, body = route if route is not None else (404, {"Content-Type": "text/plain"}, b"not found")
            head = f"HTTP/1.1 {status} X\r\nContent-Length: {len(body)}\r\nConnection: close\r\n"
            head += "".join(f"{k}: {v}\r\n" for k, v in extra.items())
            writer.write(head.encode("latin-1") + b"\r\n" + body)
            await writer.drain()
        except (ConnectionError, OSError):
            pass
        finally:
            self._writers.discard(writer)
            writer.close()


@pytest.fixture
async def responder():
    r = Responder()
    await r.start()
    yield r
    await r.stop()
