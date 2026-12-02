"""내보내기 스냅숏: 내보내는 사람이 지금 읽을 수 있는 레코드만, 화면에 보내는 것과 같은 모양으로 모은다.

페이지마다 `page_chunk`(페이지를 열 때 화면이 받는 것: 하위 블록·데이터베이스와 그 행·멘션·댓글·작성자)를 하나의
`RecordMapBuilder`에 넣는다. 그래서 권한(읽을 수 없는 하위 페이지·행은 빠짐)과 속성 권한 가리기(행 값·스키마)가
화면과 똑같이 적용된다. 하위 페이지 포함이면 읽을 수 있는 중첩 페이지와 본문이 있는 행을 따라간다.
렌더러(render.py)는 DB를 보지 않고 이 스냅숏만 읽는다(스레드에서 돈다).
"""
from collections import deque
from dataclasses import dataclass, field
from itertools import islice
from pathlib import Path
from typing import Any

from app.files.access import can_read_file
from app.files.rules import file_id_from_url, path_of
from app.files.store import file_row, upload_root
from app.records.pages import page_chunk
from app.records.permissions import Lookup
from app.records.recordmap import RecordMapBuilder
from app.records.richtext import to_plain_text

MAX_RECORDS = 100_000
MAX_FILE_BYTES = 1024 * 1024 * 1024
PAGE_TYPES = ("page", "collection_view_page")
DATABASE_TYPES = ("collection_view", "collection_view_page")
MEDIA_TYPES = ("image", "video", "audio", "file", "pdf")


class SnapshotTooLarge(Exception):
    """레코드나 첨부 파일이 상한을 넘었다."""


@dataclass
class Snapshot:
    user_id: str
    records: dict[str, dict[str, dict]] = field(default_factory=dict)  # 표 → ID → 가린 값
    roles: dict[str, str] = field(default_factory=dict)  # 블록 ID → 역할
    files: dict[str, tuple[str, Path]] = field(default_factory=dict)  # /files 주소 → (이름, 디스크 경로)

    def get(self, table: str, id: Any) -> dict | None:
        return self.records.get(table, {}).get(id) if isinstance(id, str) else None

    def block(self, id: Any) -> dict | None:
        return self.get("block", id)

    def children(self, b: dict) -> list[dict]:
        """진짜 자식(부모를 되가리키는 살아 있는 블록, content 순서)."""
        out = []
        for cid in b.get("content") or []:
            c = self.block(cid)
            if c and c.get("parent_table") == "block" and c.get("parent_id") == b.get("id") and c.get("alive") is not False:
                out.append(c)
        return out

    def rows_of(self, collection_id: str) -> list[dict]:
        return self._rows.get(collection_id, [])

    def index(self) -> None:
        rows: dict[str, list[dict]] = {}
        for b in self.records.get("block", {}).values():
            if (b.get("parent_table") == "collection" and b.get("alive") is not False and not b.get("archived_by")
                    and b.get("type") == "page" and not is_template_row(b, self.get("collection", b.get("parent_id")))):
                rows.setdefault(b.get("parent_id"), []).append(b)
        self._rows = rows


def is_template_row(row: dict, collection: dict | None) -> bool:
    """데이터베이스 템플릿 페이지(행으로 내보내지 않는다): is_template 표시 또는 데이터 소스의 template_pages."""
    if row.get("is_template"):
        return True
    pages = (collection or {}).get("template_pages")
    return isinstance(pages, list) and row.get("id") in pages


def _value(entry: Any) -> dict | None:
    v = entry.get("value") if isinstance(entry, dict) else None
    v = v.get("value") if isinstance(v, dict) else None
    return v if isinstance(v, dict) else None


def _count(rm: RecordMapBuilder) -> int:
    return sum(len(v) for k, v in rm.map.items() if isinstance(v, dict) and k != "__version__")


async def _prefetch(lookup: Lookup, page_id: str) -> None:
    """페이지의 블록 트리를 단계마다 한 번에 읽어 둔다(page_chunk가 블록마다 따로 묻지 않게)."""
    frontier = [page_id]
    seen: set[str] = set()
    while frontier and len(seen) < MAX_RECORDS:
        got = await lookup.get_many("block", frontier)
        seen.update(frontier)
        nxt: list[str] = []
        for bid, b in got.items():
            if not b or (bid != page_id and b.get("type") in PAGE_TYPES):
                continue
            nxt.extend(c for c in b.get("content") or [] if isinstance(c, str) and c not in seen)
        frontier = nxt


async def collect(lookup: Lookup, user_id: str, root_ids: list[str], *, include_subpages: bool, include_files: bool) -> Snapshot:
    rm = RecordMapBuilder(lookup, user_id)
    queue: deque[str] = deque(root_ids)
    done: set[str] = set()
    rows_with_body: dict[str, list[str]] = {}  # collection ID → 본문이 있는 행 ID
    indexed = 0
    while queue:
        pid = queue.popleft()
        if pid in done:
            continue
        done.add(pid)
        await _prefetch(lookup, pid)
        await page_chunk(lookup, rm, pid, user_id)
        if _count(rm) > MAX_RECORDS:
            raise SnapshotTooLarge
        if not include_subpages:
            continue
        blocks = rm.map.get("block", {})
        # 새로 들어온 블록만 행 색인에 더한다(dict는 넣은 순서를 지킨다)
        for rid in islice(blocks, indexed, None):
            r = _value(blocks[rid])
            if (r and r.get("parent_table") == "collection" and r.get("alive") is not False and r.get("content")
                    and not r.get("is_template")):
                rows_with_body.setdefault(r.get("parent_id"), []).append(rid)
        indexed = len(blocks)
        root = _value(blocks.get(pid))
        if not root:
            continue
        # 이 페이지 안의 중첩 페이지와 데이터베이스(행 페이지는 본문이 있을 때만 따로 모은다)
        stack = [root]
        while stack:
            b = stack.pop()
            if b.get("type") in DATABASE_TYPES and b.get("collection_id"):
                col = _value(rm.map.get("collection", {}).get(b["collection_id"]))
                queue.extend(r for r in rows_with_body.get(b["collection_id"], []) if not is_template_row({"id": r}, col))
            for cid in b.get("content") or []:
                c = _value(blocks.get(cid)) if isinstance(cid, str) else None
                if not c or c.get("parent_id") != b["id"] or c.get("alive") is False:
                    continue
                if c.get("type") in PAGE_TYPES:
                    queue.append(c["id"])
                else:
                    stack.append(c)
    snap = Snapshot(user_id)
    for table, bucket in rm.map.items():
        if table == "__version__" or not isinstance(bucket, dict):
            continue
        for rid, entry in bucket.items():
            v = _value(entry)
            if v is None:
                continue
            snap.records.setdefault(table, {})[rid] = v
            if table == "block":
                snap.roles[rid] = (entry.get("value") or {}).get("role") or "none"
    snap.index()
    if include_files:
        total = 0
        for b in snap.records.get("block", {}).values():
            if b.get("type") not in MEDIA_TYPES or b.get("alive") is False:
                continue
            src = media_source(b)
            fid = file_id_from_url(src) if src.startswith("/files/") else None
            if not fid or src in snap.files:
                continue
            row = await file_row(lookup.db, fid)
            if not row or not await can_read_file(lookup, fid, user_id, row=row):
                continue
            path = path_of(upload_root(), fid)
            if not path.is_file():
                continue
            total += int(row.get("size") or 0)
            if total > MAX_FILE_BYTES:
                raise SnapshotTooLarge
            snap.files[src] = (row["name"], path)
    return snap


def media_source(b: dict) -> str:
    fmt = b.get("format") if isinstance(b.get("format"), dict) else {}
    src = fmt.get("display_source")
    if isinstance(src, str) and src:
        return src
    return to_plain_text((b.get("properties") or {}).get("source"))
