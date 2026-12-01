"""블록 트리 깊은 복사: 원본 litpage-ref/apps/server/src/dbcopy.ts를 옮긴 것.

`TreeCopier`는 복제할 블록 트리의 모든 블록에 새 ID를 주고, 데이터베이스 블록에는 새 데이터 소스(스키마·이름·템플릿,
`rows`일 때 행과 그 본문)와 그것을 가리키는 새 보기를 만든다(링크된 보기는 원래 데이터 소스를 그대로 가리킨다).
`finish`가 복사본끼리의 참조(복사된 행 사이 관계, 페이지 멘션, 직접 정렬 순서, 보기·데이터 소스 포인터)를 새 ID로 바꾼다.
댓글·공유·보관·검증 상태는 원본에 남는다. 한 번에 `MAX_COPY_BLOCKS`개까지.

화면은 데이터베이스 블록을 복제할 때(⋮⋮ › 복제) 자기 트랜잭션 안에서 새 블록, `{copied_from, nc_copy}`가 붙은 새 데이터
소스, 새 보기를 만든다. `copy_marked_sources`(원본 onBeforePersist)가 같은 쓰기에 원본의 행·템플릿을 더한다.

원본과 다른 점: 복사는 재귀 대신 차례 대기열로 해서 부모 레코드가 자식보다 먼저 나온다(연산 순서 = 부모 먼저).
요청 횟수 제한(assertCopyBudget)은 옮기지 않는다.
"""
import json
import re
from collections import deque
from copy import deepcopy
from typing import TYPE_CHECKING, Any

from app.databases.budget import spend_copy_budget
from app.databases.propaccess import redact_database_record, writable_copy_values
from app.databases.rules import DATABASE_BLOCK_TYPES
from app.records.pages import child_blocks
from app.records.permissions import Lookup, effective_role
from app.records.store import children_of, get_record, new_id, now_ms

if TYPE_CHECKING:
    from app.records.apply import Change

MAX_COPY_BLOCKS = 20_000
TOO_LARGE_MESSAGE = "This page is too large to duplicate"
_UUID_RE = re.compile(r'"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"')
# 복사본에 가져가지 않는 필드: 서버 관리 값, 댓글, 공유, 보관 상태
_SERVER_OWNED = ("version", "applied_tx_ids")
_LEFT_BEHIND = ("discussions", "permissions", "permissions_unlinked", "archived_time", "archived_by")


class CopyTooLarge(Exception):
    """복사할 블록이 상한을 넘었다."""


def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _strip(rec: dict) -> dict:
    return {k: deepcopy(v) for k, v in rec.items() if k not in _SERVER_OWNED}


def copy_fields(b: dict) -> dict:
    """블록 복사본에 가져갈 필드(깊은 사본): 서버 관리 값, 댓글, 공유, 보관 상태, 페이지 검증은 원본에 남긴다."""
    v = _strip(b)
    for k in _LEFT_BEHIND:
        v.pop(k, None)
    fmt = v.get("format")
    if isinstance(fmt, dict) and fmt.get("page_verification"):
        v["format"] = {k: val for k, val in fmt.items() if k != "page_verification"}
    return v


def _created_order(b: dict) -> tuple[float, str]:
    """만든 순서 정렬 키: (만든 시각, ID). 숫자가 아닌 만든 시각은 0으로 본다."""
    t = b.get("created_time")
    return (t if isinstance(t, (int, float)) and not isinstance(t, bool) else 0, str(b.get("id")))


def one_way_outside(schema: dict | None, copied: set[str]) -> dict | None:
    """복사본 밖 데이터 소스와의 양방향 관계는 복사본에서 한 방향이 된다(상대 데이터베이스의 역방향 속성은 계속 원본을
    가리킨다). 복사된 데이터 소스끼리의 관계는 양방향 그대로."""
    if not isinstance(schema, dict) or not schema:
        return schema
    out: dict | None = None
    for pid, p in schema.items():
        if not isinstance(p, dict) or p.get("type") != "relation" or not p.get("property") or p.get("collection_id") in copied:
            continue
        if out is None:
            out = dict(schema)
        out[pid] = {k: v for k, v in p.items() if k != "property"}
    return out if out is not None else schema


class TreeCopier:
    def __init__(self, lookup: Lookup, user_id: str, space_id: str, *, rows: bool = True, max_blocks: int | None = None,
                 shallow: bool = False):
        self.lookup = lookup
        self.user_id = user_id
        self.space_id = space_id
        self.rows = rows
        self.max_blocks = max_blocks
        # 행 복제의 본문(원본 duplicateDatabaseRows): 하위 페이지는 빈 페이지로, 데이터베이스 블록은 복사하지 않는다
        self.shallow = shallow
        self.now = now_ms()
        # 복사본 레코드("table:id" → (table, 레코드)), 원본 ID → 복사본 ID(블록·데이터 소스·보기), 복사한 블록 수
        self.out: dict[str, tuple[str, dict]] = {}
        self.id_map: dict[str, str] = {}
        self.count = 0
        # 복사한 행(순번 순). 행의 만든 시각은 finish가 now - (개수 - 1 - 순번)으로 매긴다(고유 ID 번호가 원본 순서를 따르고 미래 시각이 없다)
        self._row_keys: list[str] = []
        self._stored: dict[str, bool] = {}
        # (원본 블록, 복사본 ID, 부모 ID, 부모 테이블, 덧붙일 필드)
        self._queue: deque[tuple[dict, str, str, str, dict]] = deque()

    async def _stored_collection(self, cid: str) -> bool:
        """이미 저장된 데이터 소스인가(이 복사가 만든 것은 아직 저장되지 않았다)."""
        if cid not in self._stored:
            self._stored[cid] = await get_record(self.lookup.db, "collection", cid) is not None
        return self._stored[cid]

    async def _role(self, block_id: Any) -> str:
        if not isinstance(block_id, str) or not block_id:
            return "none"
        return await effective_role(self.lookup, block_id, self.user_id)

    def _put(self, table: str, record: dict) -> None:
        self.out[f"{table}:{record['id']}"] = (table, record)

    def _enqueue(self, b: dict, parent_id: str, parent_table: str, extra: dict | None = None) -> str:
        nid = new_id()
        self.id_map[b["id"]] = nid
        self._queue.append((b, nid, parent_id, parent_table, extra or {}))
        return nid

    async def block(self, b: dict, parent_id: str, parent_table: str, extra: dict | None = None) -> str:
        """블록 `b`의 하위 트리를 `parent_id` 아래로 복사하고 복사본 ID를 돌려준다. 상한을 넘으면 CopyTooLarge."""
        nid = self._enqueue(b, parent_id, parent_table, extra)
        await self._drain()
        return nid

    async def _drain(self) -> None:
        while self._queue:
            b, nid, parent_id, parent_table, extra = self._queue.popleft()
            await self._copy_one(b, nid, parent_id, parent_table, extra)

    async def _copy_one(self, b: dict, nid: str, parent_id: str, parent_table: str, extra: dict) -> None:
        self.count += 1
        if self.count > (self.max_blocks or MAX_COPY_BLOCKS):
            raise CopyTooLarge
        v = copy_fields(b)
        if b.get("parent_table") == "collection":
            if parent_table == "collection" and await self._stored_collection(parent_id):
                # 기존 데이터 소스로 복사하는 행(템플릿 복제 등): 원본에서 볼 수 없었거나 새 페이지에서 편집할 수 없는 값은 남긴다
                props = await writable_copy_values(self.lookup, b, v.get("properties"), self.user_id)
                if props is not None:
                    v["properties"] = props
            else:
                # 새 데이터 소스나 데이터베이스 밖(페이지·팀·공간 아래)으로 복사하는 행: 볼 수 없는 속성의 값은 남긴다.
                # 데이터베이스 밖에서는 가리기가 더는 적용되지 않으므로 어느 복제 경로든 여기서 뺀다(원본에는 없는 검사)
                shown = await redact_database_record(self.lookup, "block", b, self.user_id)
                if shown is not b and "properties" in shown:
                    v["properties"] = deepcopy(shown["properties"])
        v.update(deepcopy(extra))
        created = self.now
        if parent_table == "collection":
            self._row_keys.append(f"block:{nid}")
        v.update({
            "id": nid, "parent_id": parent_id, "parent_table": parent_table, "space_id": self.space_id, "alive": True,
            "copied_from": b["id"], "created_time": created, "created_by_id": self.user_id, "created_by_table": "lit_user",
            "last_edited_time": created, "last_edited_by_id": self.user_id, "last_edited_by_table": "lit_user",
        })
        # 부모가 자식보다 먼저 나오게 내용을 채우기 전에 넣어 둔다
        self._put("block", v)
        content = [self._enqueue(c, nid, "block") for c in await self._copied_children(b)]
        if content:
            v["content"] = content
        else:
            v.pop("content", None)
        if b.get("type") in DATABASE_BLOCK_TYPES:
            await self._database(b, v)

    async def _copied_children(self, b: dict) -> list[dict]:
        """복사할 `b`의 자식들. 얕은 복사(`shallow`)에서는 하위 페이지의 본문과 데이터베이스 블록을 복사하지 않는다."""
        if self.shallow and b.get("type") == "page" and b.get("parent_table") != "collection":
            return []
        out: list[dict] = []
        for c in await child_blocks(self.lookup, b):
            # 이 사람에게서 공유를 끊은 하위 페이지는 남긴다(접근을 좁힐 수 있는 것은 그 페이지뿐)
            if c.get("permissions_unlinked") and await self._role(c["id"]) == "none":
                continue
            if self.shallow and c.get("type") in DATABASE_BLOCK_TYPES:
                continue
            out.append(c)
        return out

    async def children(self, src: dict, parent_id: str) -> list[str]:
        """`src` 자신은 빼고 자식들의 하위 트리를 `parent_id` 블록 아래로 복사하고 복사본 ID들을 돌려준다(행 복제의 본문).
        상한을 넘으면 CopyTooLarge."""
        ids = [self._enqueue(c, parent_id, "block") for c in await self._copied_children(src)]
        await self._drain()
        return ids

    async def _database(self, b: dict, v: dict) -> None:
        """데이터베이스 블록 `b`의 복사본 `v`에 새 데이터 소스와 보기를 만든다."""
        from app.databases.common import owned_collections_of  # 순환 import: databases.copy → databases.common → records.apply → databases.copy

        readable = await self._role(b["id"]) != "none"
        owned = await owned_collections_of(self.lookup, b) if readable else []
        for c in owned:
            self.id_map[c["id"]] = new_id()
        for c in owned:
            # 이 사람이 볼 수 없는 속성("접근 없음")은 복사하지 않는다
            cv = _strip(await redact_database_record(self.lookup, "collection", c, self.user_id))
            cv.update({
                "id": self.id_map[c["id"]], "parent_id": v["id"], "parent_table": "block", "space_id": self.space_id,
                "alive": True, "template_pages": [], "copied_from": c["id"],
            })
            self._put("collection", cv)
            await self._collection_rows(c, cv)
        # 탭 보기와 대시보드 위젯(format.dashboard_view_id가 있는 보기도 블록 아래에 산다)
        views = [x for x in await children_of(self.lookup.db, "collection_view", b["id"])
                 if x.get("alive") is not False and x.get("parent_table") == "block"]
        for x in views:
            self.id_map[x["id"]] = new_id()
        for x in views:
            xv = _strip(x)
            xv.update({"id": self.id_map[x["id"]], "parent_id": v["id"], "parent_table": "block",
                       "space_id": self.space_id, "alive": True})
            self._put("collection_view", xv)
        view_ids = b.get("view_ids")
        v["view_ids"] = [i for i in view_ids if isinstance(i, str) and i in self.id_map] if isinstance(view_ids, list) else []
        # 이 사람이 읽을 수 없는 데이터 소스를 가리키던 링크 데이터베이스는 포인터를 잃는다
        cid = b.get("collection_id")
        if isinstance(cid, str) and cid and cid not in self.id_map:
            c = await self.lookup.collection(cid)
            if not c or await self._role(c.get("parent_id")) == "none":
                v.pop("collection_id", None)

    async def _collection_rows(self, src: dict, dst: dict) -> None:
        """데이터 소스 `src`의 템플릿(항상)과 행(`rows`일 때)을 `dst` 아래 복사 대기열에 넣는다."""
        raw = src.get("template_pages")
        template_ids = [i for i in raw if isinstance(i, str)] if isinstance(raw, list) else []
        templates = set(template_ids)
        # 원본의 만든 순서(만든 시각, 같으면 ID)대로: 복사본의 만든 시각과 고유 ID 번호가 이 순서를 따른다
        stored = await children_of(self.lookup.db, "block", src["id"])
        for row in sorted(stored, key=_created_order):
            if row.get("alive") is False or row.get("parent_table") != "collection":
                continue
            is_template = bool(row.get("is_template")) or row["id"] in templates
            if not is_template and not self.rows:
                continue
            # 행 단위 규칙이 이 사람에게서 숨긴 행은 남기고, 볼 수 없는 속성의 값도 남긴다
            if await self._role(row["id"]) == "none":
                continue
            self._enqueue(row, dst["id"], "collection")  # 볼 수 없는 속성의 값은 _copy_one이 뺀다
        dst["template_pages"] = [i for i in template_ids if i in self.id_map]

    async def collection_content(self, src: dict, dst: dict) -> None:
        """데이터 소스 `src`의 템플릿(항상)과 행(`rows`일 때)을 데이터 소스 레코드 `dst` 아래로 복사한다."""
        await self._collection_rows(src, dst)
        await self._drain()

    def finish(self) -> dict[str, tuple[str, dict]]:
        """복사본끼리의 참조를 새 ID로 바꾸고 저장할 복사본 레코드들을 돌려준다."""
        copied = set(self.id_map.values())
        n = len(self._row_keys)
        for i, key in enumerate(self._row_keys):
            rec = self.out[key][1]
            rec["created_time"] = rec["last_edited_time"] = self.now - (n - 1 - i)

        def swap(m: re.Match) -> str:
            n = self.id_map.get(m.group(1))
            return f'"{n}"' if n else m.group(0)

        originals = dict(self.out)
        for key, (table, record) in originals.items():
            rec = json.loads(_UUID_RE.sub(swap, json.dumps(record, ensure_ascii=False)))
            if "copied_from" in record:
                rec["copied_from"] = record["copied_from"]
            if table == "collection" and "schema" in rec:
                rec["schema"] = one_way_outside(rec["schema"], copied)
            if (table == "collection_view" and isinstance(rec.get("page_sort"), list)
                    and self._view_source(record, originals) in self.id_map):
                # 복사된 데이터 소스의 보기: 직접 정렬은 복사된 행만. 바깥 데이터 소스를 가리키는 연결 보기는 그대로
                rec["page_sort"] = [i for i in rec["page_sort"] if i in copied]
            self.out[key] = (table, rec)
        return self.out

    @staticmethod
    def _view_source(view: dict, originals: dict[str, tuple[str, dict]]) -> str | None:
        """보기(바꾸기 전)가 가리키는 원본 데이터 소스 ID: format.collection_pointer, 없으면 그 블록의 collection_id."""
        pointer = _dict(_dict(view.get("format")).get("collection_pointer")).get("id")
        if pointer is None:
            host = originals.get(f"block:{view.get('parent_id')}")
            pointer = host[1].get("collection_id") if host else None
        return pointer if isinstance(pointer, str) else None


async def copy_marked_sources(lookup: Lookup, user_id: str, changed: "dict[str, Change]") -> None:
    """화면이 복제한 데이터 소스(`nc_copy` 표시)에 원본의 행·템플릿을 같은 쓰기로 더한다(원본 onBeforePersist).
    `changed`를 제자리에서 고친다. 한 호출에서 복사하는 블록은 모든 데이터 소스를 합쳐 `MAX_COPY_BLOCKS`개까지,
    넘으면 TransactionError(413)(원본은 데이터 소스마다 따로 셌다)."""
    from app.records.apply import Change, TransactionError  # 순환 import: databases.copy → records.apply

    db = lookup.db
    marked = [ch for ch in changed.values() if ch.table == "collection" and "nc_copy" in ch.record]
    if not marked:
        return
    # 이번 쓰기가 처음 만드는 데이터 소스와 보기(저장소 조회는 레코드마다 한 번)
    fresh: set[str] = set()
    for x in changed.values():
        if x.table == "collection" and await get_record(db, "collection", x.record["id"]) is None:
            fresh.add(x.record["id"])
    new_views = [x.record for x in changed.values()
                 if x.table == "collection_view" and await get_record(db, "collection_view", x.record["id"]) is None]
    copied_blocks = 0
    for ch in marked:
        c = ch.record
        mode = c.pop("nc_copy")  # 저장하지 않는다
        if not mode or c["id"] not in fresh:
            continue  # 이번 쓰기가 처음 만든 데이터 소스만
        src_id = c.get("copied_from")
        src = await get_record(db, "collection", src_id) if isinstance(src_id, str) and src_id else None
        host_id = src.get("parent_id") if src else None
        if (not src or src.get("alive") is False or not isinstance(host_id, str) or not host_id
                or await effective_role(lookup, host_id, user_id) == "none"):
            continue
        space_id = c.get("space_id") or ch.space_id
        copier = TreeCopier(lookup, user_id, space_id or "", rows=mode == "with_content")
        copier.count = copied_blocks  # 상한은 이번 호출 전체에 걸린다
        copier.id_map[src["id"]] = c["id"]
        try:
            await copier.collection_content(src, c)
        except CopyTooLarge:
            raise TransactionError(TOO_LARGE_MESSAGE, 413) from None
        # 사용자별 복사 예산: 넘으면 PayloadTooLargeError가 applyChanges 전체를 거절한다(아무것도 저장하지 않는다)
        spend_copy_budget(user_id, copier.count - copied_blocks)
        copied_blocks = copier.count
        for key, (table, rec) in copier.finish().items():
            changed[key] = Change(table, rec, space_id)
            if table == "collection":
                fresh.add(rec["id"])
        id_map = copier.id_map
        # 데이터 소스 자체는 화면이 썼다: 템플릿 목록을 복사된 템플릿으로
        c["template_pages"] = [id_map[i] for i in c.get("template_pages") or [] if i in id_map]
        # 화면이 쓴 복사본 보기: 직접 정렬 순서는 복사된 행을 따른다
        for v in new_views:
            host = changed.get(f"block:{v.get('parent_id')}")
            pointer = _dict(_dict(v.get("format")).get("collection_pointer")).get("id")
            source_id = pointer if pointer is not None else (host.record.get("collection_id") if host else None)
            if source_id != c["id"] or not isinstance(v.get("page_sort"), list):
                continue
            v["page_sort"] = [id_map[i] for i in v["page_sort"] if isinstance(i, str) and i in id_map]
        # 이번 쓰기가 만든 데이터 소스 밖과의 양방향 관계는 복사본에서 한 방향
        if "schema" in c:
            c["schema"] = one_way_outside(c["schema"], fresh)
