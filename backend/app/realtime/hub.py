"""실시간 허브: 같은 공간 사용자에게 레코드 변경을 밀어 주고, 페이지를 보는 사람(접속자)을 중계한다.

원본 litpage-ref/apps/server/src/realtime.ts를 옮긴 것. 메시지 모양은 원본과 같다.
허브는 메모리에만 산다(uvicorn 워커 하나 기준). 접근 확인은 주입받는 비동기 콜백이라 테스트에서는 가짜를 넣는다.
레코드 방송은 요청 경로에서 떼어 냈다: broadcast는 방송 대기열에 넣고 바로 돌아오고, 방송 전담 태스크 하나가
커밋 순서대로 클라이언트마다 접근 확인(records) 한 번으로 계산해 클라이언트별 전송 큐에 넣는다.
옮기지 않은 것: isConnected(알림 메일 기능이 아직 없다). endUserSessions는 end_sessions(세션을 끝내는 계정 RPC가 부름).
"""
import asyncio
import json
import logging
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.records.apply import Change

logger = logging.getLogger(__name__)

MAX_PRESENCE_CHARS = 4096
MAX_SUBSCRIBE = 100
# 클라이언트마다 보내기를 기다리는 메시지가 이만큼 쌓이면(읽지 않는 탭) 연결을 닫는다
MAX_QUEUED = 1000
# 권한에 영향을 줄 수 있는 테이블(블록의 permissions·parent_id·alive, collection의 permission_rules 등은 변경 내용으로 판단하지 않고 테이블로 본다)
PERMISSION_TABLES = {"block", "collection", "space", "team"}


class Connection(Protocol):
    async def send_text(self, data: str) -> None: ...


class Access(Protocol):
    async def page(self, page_id: str, user_id: str) -> bool:
        """user_id가 page_id를 열 수 있나(그 페이지의 접속자를 보고 보일 수 있나)."""

    async def space(self, space_id: str, user_id: str) -> bool:
        """user_id가 워크스페이스 space_id의 멤버인가."""

    async def records(self, changes: list[Change], user_id: str) -> list[dict]:
        """user_id에게 보낼 레코드 목록 {"table","id","version","value","role"}. 역할이 none인 레코드는 빼고,
        value는 그 사람이 볼 수 있는 모양(다른 워크스페이스 사람의 이메일, 속성 권한 등을 가린 것)."""


@dataclass(eq=False)
class Client:
    conn: Connection
    user_id: str
    client_id: str
    spaces: set[str] = field(default_factory=set)
    page: str | None = None
    presence: dict | None = None
    open: bool = True
    queue: asyncio.Queue = field(default_factory=asyncio.Queue)
    writer: asyncio.Task | None = None
    session: str = ""  # 연결할 때 쓴 세션 토큰의 SHA-256(세션을 끝낼 때 그 연결을 닫으려고)


class Hub:
    def __init__(self, access: Access):
        self.access = access
        self.clients: set[Client] = set()
        self._closing: set[asyncio.Future] = set()
        # 방송 대기열과 그것을 순서대로 처리하는 전담 태스크(처음 방송할 때 그 이벤트 루프에 만든다)
        self._pending: asyncio.Queue | None = None
        self._worker: asyncio.Task | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        # 권한에 영향을 줄 수 있는 변경이 방송됐고 접속자 재확인이 아직 안 됐다(재확인은 대기열이 빌 때 한 번으로 합친다)
        self._presence_dirty = False

    async def _writer(self, client: Client) -> None:
        """클라이언트 하나의 전송 전담 태스크: 순서대로 보내고, 느려도 방송 전담 태스크를 붙잡지 않는다."""
        try:
            while True:
                data = await client.queue.get()
                try:
                    await client.conn.send_text(data)
                except Exception:
                    client.open = False  # 이미 끊긴 연결: 이후 방송에서 빼고, 정리는 disconnect가 맡는다
                    return
                finally:
                    client.queue.task_done()
        except asyncio.CancelledError:
            pass

    async def _send(self, client: Client, payload: Any) -> None:
        """큐에 넣고 바로 돌아온다(원본 ws.send처럼). 큐가 넘치면 그 연결을 닫는다."""
        if not client.open:
            return
        if client.queue.qsize() >= MAX_QUEUED:
            self._drop(client)
            return
        client.queue.put_nowait(payload if isinstance(payload, str) else json.dumps(payload))

    def _drop(self, client: Client) -> None:
        client.open = False
        if client.writer:
            client.writer.cancel()
        close = getattr(client.conn, "close", None)
        if close:
            task = asyncio.ensure_future(self._close(close))
            self._closing.add(task)
            task.add_done_callback(self._closing.discard)

    @staticmethod
    async def _close(close) -> None:
        try:
            await asyncio.wait_for(close(), timeout=5)
        except Exception:
            pass

    async def drain(self) -> None:
        """지금까지 넣은 방송이 모두 처리되고, 클라이언트 큐의 메시지가 모두 전송될 때까지 기다린다(테스트용)."""
        if self._pending is not None and self._loop is asyncio.get_running_loop():
            await self._broadcast_queue().join()
        for c in list(self.clients):
            if c.open:
                await c.queue.join()

    async def connect(self, conn: Connection, user_id: str, client_id: str, session: str = "") -> Client:
        client = Client(conn=conn, user_id=user_id, client_id=client_id[:100], session=session)
        client.writer = asyncio.ensure_future(self._writer(client))
        self.clients.add(client)
        await self._send(client, {"type": "hello", "userId": user_id})
        return client

    async def disconnect(self, client: Client) -> None:
        client.open = False
        if client.writer:
            client.writer.cancel()
        self.clients.discard(client)
        if client.page:
            await self._send_presence(client.page)

    async def handle(self, client: Client, raw: str) -> None:
        try:
            msg = json.loads(raw)
        except ValueError:
            return
        if not isinstance(msg, dict):
            return
        kind = msg.get("type")
        if kind == "subscribe" and isinstance(msg.get("spaceIds"), list):
            # 멤버인 공간만(레코드별 권한 검사는 방송 때마다 따로 한다)
            spaces: set[str] = set()
            for sid in msg["spaceIds"][:MAX_SUBSCRIBE]:
                if isinstance(sid, str) and await self.access.space(sid, client.user_id):
                    spaces.add(sid)
            client.spaces = spaces
        elif kind == "presence":
            prev = client.page
            page_id = msg.get("pageId") if isinstance(msg.get("pageId"), str) else None
            # 접속자 정보는 열 수 있는 페이지에서만 나누고, 데이터는 작게 유지한다
            client.page = page_id if page_id and await self.access.page(page_id, client.user_id) else None
            data = msg.get("data")
            if not (isinstance(data, dict) and len(json.dumps(data, separators=(",", ":"), ensure_ascii=False)) <= MAX_PRESENCE_CHARS):
                data = None
            client.presence = data if client.page else None
            if prev and prev != client.page:
                await self._send_presence(prev)
            if client.page:
                await self._send_presence(client.page)
        elif kind == "ping":
            t = msg.get("t")
            await self._send(client, {"type": "pong", "t": t if isinstance(t, (int, float)) and not isinstance(t, bool) else None})

    async def _send_presence(self, page_id: str) -> None:
        viewers = [c for c in list(self.clients) if c.page == page_id]
        payload = json.dumps(
            {
                "type": "presence",
                "pageId": page_id,
                "viewers": [{"userId": c.user_id, "clientId": c.client_id, "data": c.presence} for c in viewers],
            }
        )
        for c in viewers:
            await self._send(c, payload)

    async def broadcast(self, changes: list[Change], origin_client_id: str | None) -> None:
        """커밋 뒤 훅: 방송 대기열에 넣고 바로 돌아온다(요청이 권한 계산·전송을 기다리지 않는다).
        실제 계산·전송은 방송 전담 태스크가 대기열 순서(= 커밋 순서)대로 한다."""
        if not changes or not any(c.open for c in self.clients):
            return  # 받을 사람이 없다(전에도 이 경우는 아무것도 하지 않았다)
        self._broadcast_queue().put_nowait((list(changes), origin_client_id))

    def _broadcast_queue(self) -> asyncio.Queue:
        """방송 대기열. 전담 태스크가 없거나 끝났으면 지금 이벤트 루프에 새로 띄운다.
        (테스트처럼 이벤트 루프가 바뀌면 이전 루프에 묶인 대기열은 버리고 새로 만든다.)"""
        loop = asyncio.get_running_loop()
        if self._loop is not loop or self._pending is None:
            self._pending = asyncio.Queue()
            self._loop = loop
            self._worker = None
        if self._worker is None or self._worker.done():
            self._worker = loop.create_task(self._broadcast_worker(self._pending))
        return self._pending

    async def _broadcast_worker(self, pending: asyncio.Queue) -> None:
        """방송 전담 태스크: 대기열 순서대로 하나씩 처리한다. 한 방송이 실패해도 기록만 하고 다음으로 간다."""
        while True:
            changes, origin_client_id = await pending.get()
            try:
                await self._deliver(changes, origin_client_id)
                if self._presence_dirty and pending.empty():
                    # 놓치지 않고 합치기만: 확인하는 동안 들어온 방송은 대기열에 남아 있다가 dirty를 다시 세운다.
                    # task_done 전에 하므로 drain()이 재확인까지 기다린다.
                    self._presence_dirty = False
                    await self._recheck_pages()
            except Exception:
                logger.exception("실시간 방송 처리에 실패했습니다")
            finally:
                pending.task_done()

    async def _deliver(self, changes: list[Change], origin_client_id: str | None) -> None:
        """방송 하나를 처리한다: 클라이언트마다 받을 변경을 고르고, 접근 확인 한 번(세션 하나)으로 역할·가리기를 계산해 보낸다."""
        for c in list(self.clients):
            if not c.open:
                continue
            relevant = []
            for ch in changes:
                rec = ch.record
                if ch.space_id and ch.space_id not in c.spaces and ch.table != "lit_user":
                    # 사용자 소유 레코드(본인의 space_view, user_root, 설정 등)는 구독 없이도 주인에게 간다.
                    # 게스트는 호스트 공간을 구독하지 않으니, 페이지를 열고 있는 동안은 읽을 수 있는 변경을 받는다
                    # (나머지는 access.records의 역할 검사가 걸러 낸다).
                    owner = c.user_id in (rec.get("parent_id"), rec.get("id"), rec.get("user_id"))
                    if not owner and not c.page:
                        continue
                relevant.append(ch)
            if not relevant:
                continue
            try:
                visible = await self.access.records(relevant, c.user_id)
            except Exception:
                # 한 사람의 계산이 실패해도 나머지 사람에게는 보낸다
                logger.exception("실시간 방송의 접근 확인에 실패했습니다(user=%s)", c.user_id)
                continue
            if visible:
                await self._send(c, {"type": "records", "origin": origin_client_id, "records": visible})
        # 접속자 재확인은 레코드를 보낸 뒤, 대기열이 빌 때 한 번 한다(워커 참고). 보낸 레코드는 access.records가 이미
        # 역할로 걸렀으므로 순서는 안전에 영향이 없다.
        if any(ch.table in PERMISSION_TABLES for ch in changes):
            self._presence_dirty = True

    async def _recheck_pages(self) -> None:
        """페이지를 연 접속자가 아직 그 페이지를 열 수 있는지 다시 확인하고, 잃었으면 page_access_lost를 보내고 접속자에서 뺀다."""
        checked: dict[tuple[str, str], bool] = {}  # 같은 (사용자, 페이지)는 한 번만
        lost: set[str] = set()
        for c in list(self.clients):
            if not c.open or not c.page:
                continue
            page = c.page  # await 동안 presence 메시지로 페이지가 바뀔 수 있으니 확인한 페이지를 기억해 둔다
            key = (c.user_id, page)
            if key not in checked:
                try:
                    checked[key] = await self.access.page(page, c.user_id)
                except Exception:
                    logger.exception("접속자 접근 재확인에 실패했습니다(user=%s)", c.user_id)
                    checked[key] = True  # 확인하지 못하면 그대로 둔다
            if not checked[key] and c.page == page:
                # 그 사람에게만 한 번 알린다(page를 비우니 다음 재확인에서는 다시 오지 않는다)
                await self._send(c, {"type": "page_access_lost", "pageId": page})
                lost.add(page)
                c.page = None
                c.presence = None
        for page_id in lost:
            await self._send_presence(page_id)

    def end_sessions(self, user_id: str, *, only: str | None = None, keep: str | None = None) -> int:
        """끝낸 세션의 열린 연결을 닫는다(원본 endUserSessions). only: 그 세션(토큰 해시)만, keep: 그 세션은 남김.
        닫은 연결 수를 돌려준다. 정리(접속자 목록 등)는 연결이 끊길 때 disconnect가 맡는다."""
        closed = 0
        for c in list(self.clients):
            if c.user_id != user_id or not c.open:
                continue
            if (only is not None and c.session != only) or (keep is not None and c.session == keep):
                continue
            self._drop(c)
            closed += 1
        return closed

    async def notify_user(self, user_id: str, payload: dict) -> None:
        text = json.dumps(payload)
        for c in list(self.clients):
            if c.user_id == user_id:
                await self._send(c, text)
