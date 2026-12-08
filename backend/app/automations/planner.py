"""자동화·버튼 데이터 단계 계획: 원본 shared/automation/runtime.ts의 AutomationPlanner(수식·변수·블록 넣기 제외).

단계들(속성 바꾸기·페이지 추가·페이지 바꾸기)을 이미 바꾼 레코드 위에서(overlay) 연산으로 계획한다. 뒤 단계는 앞 단계의
결과("2단계에서 추가한 페이지")를 본다. 호출한 쪽이 연산 전체를 한 번에 `apply_transactions`로 적용하므로 권한은
transaction guard가 실행하는 사람(자동화를 만든 사람·버튼을 누른 사람) 기준으로 검사한다.
읽기는 실행하는 사람이 열 수 있는 행만 본다(열 수 없는 행은 읽지도 바꾸지도 않는다).
"""
import calendar
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.automations.model import FILTER_MESSAGE, FORMULA_MESSAGE, LIMITS, AutomationError
from app.automations.values import (
    EDITABLE_PROPERTY_TYPES, UnsupportedFilter, decode, matches_filter, number_text, raw_of, split_multi,
)
from app.databases.propaccess import redact_database_record
from app.databases.rules import DEFAULT_TIME_ZONE
from app.databases.subitems import encode_relation
from app.records.archive import is_archived_record
from app.records.ops import apply_operation
from app.records.permissions import Lookup, effective_role
from app.records.richtext import ATOM_KEYS, annotations_of, to_plain_text
from app.records.store import children_of, new_id
from app.records.verification import encode_people

OPTION_COLORS = ("default", "gray", "brown", "orange", "yellow", "green", "blue", "purple", "pink", "red")


def _zone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or DEFAULT_TIME_ZONE)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo(DEFAULT_TIME_ZONE)


def combine(current: list[str], values: list[str], op: str) -> list[str]:
    """목록 값의 set(바꾸기)·add·remove·toggle."""
    if op == "add":
        return list(dict.fromkeys([*current, *values]))
    if op == "remove":
        return [x for x in current if x not in values]
    if op == "toggle":
        out = [x for x in current if x not in values]
        out.extend(v for v in values if v not in current)
        return out
    if op == "clear":
        return []
    return list(dict.fromkeys(values))


def _add_months(d: date, months: int) -> date:
    total = d.month - 1 + months
    y, m = d.year + total // 12, total % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


class Planner:
    def __init__(self, lookup: Lookup, *, run_as: str, actor_id: str, page: dict | None, now: int,
                 time_zone: str | None, space_id: str):
        self.lookup = lookup
        self.run_as = run_as
        self.actor_id = actor_id
        self.page = page
        self.now = now
        self.time_zone = time_zone or DEFAULT_TIME_ZONE
        self.space_id = space_id
        self.ops: list[dict] = []
        self.overlay: dict[str, dict | None] = {}
        self.step_pages: dict[str, tuple[list[str], bool]] = {}
        self.templates: list[tuple[str, str]] = []
        self.created: list[str] = []
        self.edited: list[str] = []
        self._readable: dict[str, bool] = {}

    # ---------- 읽기 ----------

    async def get(self, table: str, rid: str | None) -> dict | None:
        if not rid:
            return None
        k = f"{table}:{rid}"
        if k in self.overlay:
            return self.overlay[k]
        return await self.lookup.get(table, rid)

    async def can_read(self, block_id: str) -> bool:
        if f"block:{block_id}" in self.overlay:
            return True  # 이번 실행이 만든·바꾼 페이지
        if block_id not in self._readable:
            self._readable[block_id] = await effective_role(self.lookup, block_id, self.run_as) != "none"
        return self._readable[block_id]

    async def rows(self, collection_id: str) -> list[dict]:
        out: list[dict] = []
        seen: set[str] = set()
        for r in await children_of(self.lookup.db, "block", collection_id):
            seen.add(r["id"])
            cur = await self.get("block", r["id"]) or r
            if cur.get("alive") is False or cur.get("parent_table") != "collection" or cur.get("parent_id") != collection_id \
                    or cur.get("is_template") or is_archived_record(cur):
                continue
            if await self.can_read(cur["id"]):
                out.append(cur)
        for k, b in self.overlay.items():
            if not k.startswith("block:") or not b or b["id"] in seen:
                continue
            if b.get("alive") is not False and b.get("parent_table") == "collection" and b.get("parent_id") == collection_id \
                    and not b.get("is_template"):
                out.append(b)
        return out

    async def current_page(self) -> dict | None:
        if not self.page:
            return None
        return await self.get("block", self.page["id"]) or self.page

    async def push(self, op: dict) -> None:
        op["pointer"].setdefault("spaceId", self.space_id)
        if not op["pointer"].get("spaceId"):
            op["pointer"]["spaceId"] = self.space_id
        self.ops.append(op)
        t, rid = op["pointer"]["table"], op["pointer"]["id"]
        self.overlay[f"{t}:{rid}"] = apply_operation(await self.get(t, rid), op)

    async def _touch(self, block_id: str, space_id: str) -> None:
        await self.push({"pointer": {"table": "block", "id": block_id, "spaceId": space_id}, "path": [], "command": "update",
                         "args": {"last_edited_time": self.now, "last_edited_by_id": self.run_as,
                                  "last_edited_by_table": "lit_user"}})

    # ---------- 값 ----------

    def _today(self) -> date:
        return datetime.fromtimestamp(self.now / 1000, _zone(self.time_zone)).date()

    def _context_parts(self, key: str, page: dict | None) -> list[dict]:
        if key == "page":
            if not page:
                raise AutomationError("대상을 고르세요.")
            return [{"kind": "page", "id": page["id"]}]
        if key == "actor":
            return [{"kind": "user", "id": self.actor_id}]
        if key == "page_creator":
            uid = (page or {}).get("created_by_id")
            return [{"kind": "user", "id": uid}] if isinstance(uid, str) else []
        if key == "now":
            dt = datetime.fromtimestamp(self.now / 1000, _zone(self.time_zone))
            return [{"kind": "date", "date": {"type": "datetime", "start_date": dt.strftime("%Y-%m-%d"),
                                               "start_time": dt.strftime("%H:%M"), "time_zone": self.time_zone}}]
        if key == "today":
            return [{"kind": "date", "date": {"type": "date", "start_date": self._today().isoformat()}}]
        return []

    @staticmethod
    def from_value(v: dict) -> list[dict]:
        k = v["kind"]
        if k == "text":
            return [{"kind": "text", "text": v["text"], "rich": v.get("rich") or []}] if v["text"] or v.get("rich") else []
        if k == "number":
            return [] if v["number"] is None else [{"kind": "number", "value": v["number"]}]
        if k == "checkbox":
            return [{"kind": "checkbox", "value": v["checked"]}]
        if k == "select":
            return [{"kind": "option", "name": n} for n in v["names"]]
        if k == "date":
            return [{"kind": "date", "date": v["date"]}] if v["date"] else []
        if k == "person":
            return [{"kind": "user", "id": i} for i in v["ids"]]
        if k == "relation":
            return [{"kind": "page", "id": i} for i in v["ids"]]
        if k == "file":
            return [{"kind": "text", "text": s} for s in split_multi(v["text"])]
        return []

    async def resolve(self, ref: dict) -> list[dict]:
        t = ref.get("type")
        if t == "text":
            return [{"kind": "text", "text": ref["text"]}] if ref.get("text") else []
        if t == "option":
            return [{"kind": "option", "name": ref["name"]}]
        if t in ("user", "page"):
            return [{"kind": t, "id": ref["id"]}]
        if t == "date":
            return [{"kind": "date", "date": ref["date"]}]
        if t == "checkbox":
            return [{"kind": "checkbox", "value": bool(ref.get("checked"))}]
        if t == "relative_date":
            base, n, unit = self._today(), int(ref["amount"]), ref["unit"]
            d = base + timedelta(days=n) if unit == "day" else base + timedelta(weeks=n) if unit == "week" \
                else _add_months(base, n) if unit == "month" else _add_months(base, 12 * n)
            return [{"kind": "date", "date": {"type": "date", "start_date": d.isoformat()}}]
        if t == "context":
            return self._context_parts(ref.get("key"), await self.current_page())
        if t == "property":
            page = await self.current_page()
            if not page:
                raise AutomationError("대상을 고르세요.")
            col = await self.get("collection", page.get("parent_id")) if page.get("parent_table") == "collection" else None
            prop = ((col or {}).get("schema") or {}).get(ref["property"])
            if not isinstance(prop, dict):
                raise AutomationError("속성이 더 이상 없습니다.")
            # 실행하는 사람에게 가려진 값은 옮기지 않는다
            shown = await redact_database_record(self.lookup, "block", page, self.run_as)
            return self.from_value(decode(raw_of(shown, ref["property"], prop), prop, shown))
        if t == "step":
            s = self.step_pages.get(ref["step"])
            if not s:
                raise AutomationError("참조한 값을 쓸 수 없습니다.")
            return [{"kind": "page", "id": i} for i in s[0]]
        if t in ("formula", "variable"):
            raise AutomationError(FORMULA_MESSAGE)
        return []

    async def resolve_all(self, refs: list[dict]) -> list[dict]:
        out: list[dict] = []
        for r in refs or []:
            out.extend(await self.resolve(r))
        return out

    @staticmethod
    def rich_of(parts: list[dict]) -> list:
        out: list = []
        for p in parts:
            k = p["kind"]
            if k == "text":
                if p.get("rich"):
                    out.extend(p["rich"])
                elif p["text"]:
                    out.append([p["text"]])
            elif k == "number":
                out.append([number_text(p["value"])])
            elif k == "checkbox":
                out.append(["true" if p["value"] else "false"])
            elif k == "option":
                out.append([p["name"]])
            elif k == "user":
                out.append(["‣", [["u", p["id"]]]])
            elif k == "page":
                out.append(["‣", [["p", p["id"]]]])
            elif k == "date":
                out.append(["‣", [["d", p["date"]]]])
        merged: list = []
        for d in out:
            if merged and len(merged[-1]) == 1 and len(d) == 1:
                merged[-1] = [merged[-1][0] + d[0]]
            else:
                merged.append(d)
        return merged

    async def mail_name(self, user_id: str, names: dict | None = None) -> str:
        """메일에서 부르는 이름: 메일 단계에서 고친 이름, 없으면 '이름 직급'(직급이 없으면 이름만)."""
        if names and isinstance(names.get(user_id), str):
            return names[user_id]
        u = await self.get("lit_user", user_id)
        name = u.get("name") if u else None
        if not name:
            return ""
        prefs = ((await self.get("user_settings", user_id)) or {}).get("settings")
        job = prefs.get("job_title") if isinstance(prefs, dict) else None
        # 이름이 이미 직급으로 끝나면('사장님' + 직급 '사장님') 또 붙이지 않는다
        return f"{name} {job}" if isinstance(job, str) and job and not name.endswith(job) else name

    async def plain_of(self, parts: list[dict], *, mail: bool = False, names: dict | None = None) -> str:
        """멘션은 이름·제목으로 읽는 글자(알림 미리 보기, URL 같은 속성).
        mail이면 사람은 '@이름' 대신 '이름 직급'(사내 로그인이 채운 직급, 없으면 이름만).
        names(사람 ID → 이름)에 있는 사람은 그 이름 그대로(메일 단계에서 고친 이름)."""
        out: list[str] = []
        for d in self.rich_of(parts):
            atom = next((a for a in annotations_of(d) if a and a[0] in ATOM_KEYS), None)
            if atom is None:
                out.append(d[0])
            elif atom[0] == "u" and mail:
                out.append(await self.mail_name(atom[1], names))
            elif atom[0] == "u":
                u = await self.get("lit_user", atom[1])
                name = u.get("name") if u else None
                out.append(f"@{name}" if name else "")
            elif atom[0] == "p":
                # 실행하는 사람이 열 수 없는 페이지의 제목은 글자로 옮기지 않는다
                b = await self.get("block", atom[1]) if isinstance(atom[1], str) and await self.can_read(atom[1]) else None
                title = to_plain_text(((b or {}).get("properties") or {}).get("title")) if b else ""
                out.append(title or "제목 없음")
            elif atom[0] == "d":
                day = str((atom[1] or {}).get("start_date") or "") if isinstance(atom[1], dict) else ""
                out.append(day.replace("-", "") if mail else day)  # 메일은 20261203 꼴
        return "".join(out)

    # ---------- 속성 바꾸기 ----------

    async def encode_edit(self, prop: dict, edit: dict, parts: list[dict], current: Any, space_id: str) -> tuple[list | None, list[dict]]:
        new_options: list[dict] = []
        t = prop.get("type")
        name = prop.get("name") or ""
        if edit["op"] == "clear":
            return ([["No"]] if t == "checkbox" else None), new_options

        def texts() -> list[str]:
            vals = []
            for p in parts:
                k = p["kind"]
                s = p["text"] if k == "text" else number_text(p["value"]) if k == "number" else p["name"] if k == "option" \
                    else ("true" if p["value"] else "false") if k == "checkbox" else ""
                if s != "":
                    vals.append(s)
            return vals

        if t in ("title", "text"):
            rich = self.rich_of(parts)
            return (rich or None), new_options
        if t in ("url", "email", "phone_number"):
            s = (await self.plain_of(parts)).strip()
            return ([[s]] if s else None), new_options
        if t == "number":
            n = None
            for p in parts:
                if p["kind"] == "number":
                    n = p["value"]
                    break
                if p["kind"] == "text" and p["text"].strip():
                    try:
                        x = float(p["text"].replace(",", "").strip())
                    except ValueError:
                        continue
                    if x == x and abs(x) != float("inf"):
                        n = x
                        break
            if n is None and parts:
                raise AutomationError(f"{name}에 맞지 않는 값입니다.")
            return ([[number_text(n)]] if n is not None else None), new_options
        if t == "checkbox":
            cur = decode(current, prop)["checked"]
            if edit["op"] == "toggle":
                return [["No" if cur else "Yes"]], new_options
            p = parts[0] if parts else None
            if not p:
                v = False
            elif p["kind"] == "checkbox":
                v = p["value"]
            elif p["kind"] == "number":
                v = p["value"] != 0
            elif p["kind"] == "text":
                v = p["text"].strip().lower() in ("true", "yes", "checked", "1")
            else:
                v = True
            return [["Yes" if v else "No"]], new_options
        if t in ("select", "status", "multi_select"):
            names: list[str] = []
            for s in texts():
                names.extend(split_multi(s) if t == "multi_select" else [s.strip()])
            names = [n.replace(",", " ").strip() for n in names if n.strip()]
            options = prop.get("options") if isinstance(prop.get("options"), list) else []
            for n in names:
                if any(isinstance(o, dict) and o.get("value") == n for o in options) or any(o["value"] == n for o in new_options):
                    continue
                if t == "status":
                    raise AutomationError(f"“{n}”은(는) {name}의 옵션이 아닙니다.")
                new_options.append({"id": new_id(), "value": n,
                                    "color": OPTION_COLORS[(len(options) + len(new_options)) % len(OPTION_COLORS)]})
            if t != "multi_select":
                return ([[names[-1]]] if names else None), new_options
            cur_names = split_multi(to_plain_text(current) if isinstance(current, list) else "")
            nxt = combine(cur_names, names, edit["op"])
            return ([[",".join(nxt)]] if nxt else None), new_options
        if t == "person":
            ids = [p["id"] for p in parts if p["kind"] == "user"]
            if parts and not ids:
                raise AutomationError(f"{name}에 맞지 않는 값입니다.")
            return encode_people(combine(decode(current, prop)["ids"], ids, edit["op"])), new_options
        if t == "relation":
            ids = [p["id"] for p in parts if p["kind"] == "page"]
            if parts and not ids:
                raise AutomationError(f"{name}에 맞지 않는 값입니다.")
            nxt = combine(decode(current, prop)["ids"], ids, edit["op"])
            if prop.get("limit") == 1 and len(nxt) > 1:
                nxt = nxt[-1:]
            return (encode_relation(nxt, space_id) or None), new_options
        if t == "date":
            p = next((x for x in parts if x["kind"] == "date"), None)
            if not p and parts:
                raise AutomationError(f"{name}에 맞지 않는 값입니다.")
            return ([["‣", [["d", p["date"]]]]] if p else None), new_options
        if t == "file":
            files: list = []
            for i, u in enumerate(texts()):
                if i:
                    files.append([","])
                files.append([u, [["a", u]]])
            return (files or None), new_options
        raise AutomationError("여기에는 이 종류의 속성을 쓸 수 없습니다.")

    async def apply_edits(self, page_id: str, edits: list[dict], step_id: str) -> None:
        page = await self.get("block", page_id)
        if not page or page.get("alive") is False:
            raise AutomationError("대상을 고르세요.", step_id)
        col = await self.get("collection", page.get("parent_id")) if page.get("parent_table") == "collection" else None
        if not col:
            raise AutomationError("데이터베이스를 찾을 수 없습니다.", step_id)
        space_id = page.get("space_id") or self.space_id
        changed = False
        for edit in edits:
            prop = (col.get("schema") or {}).get(edit["property"])
            if not isinstance(prop, dict):
                raise AutomationError("속성이 더 이상 없습니다.", step_id)
            if prop.get("type") not in EDITABLE_PROPERTY_TYPES:
                raise AutomationError("여기에는 이 종류의 속성을 쓸 수 없습니다.", step_id)
            parts = await self.resolve_all(edit["values"])
            key = "title" if edit["property"] == "title" or prop.get("type") == "title" else edit["property"]
            fresh = await self.get("block", page_id) or page
            raw, new_options = await self.encode_edit(prop, edit, parts, (fresh.get("properties") or {}).get(key), space_id)
            if new_options:
                latest = await self.get("collection", col["id"]) or col
                cur = ((latest.get("schema") or {}).get(edit["property"]) or {}).get("options") or []
                await self.push({"pointer": {"table": "collection", "id": col["id"], "spaceId": col.get("space_id") or space_id},
                                 "path": ["schema", edit["property"], "options"], "command": "set", "args": [*cur, *new_options]})
            await self.push({"pointer": {"table": "block", "id": page_id, "spaceId": space_id},
                             "path": ["properties", key], "command": "set", "args": raw if raw is not None else []})
            changed = True
        if changed:
            await self._touch(page_id, space_id)
            if page_id not in self.created and page_id not in self.edited:
                self.edited.append(page_id)

    # ---------- 단계 ----------

    async def edit_property(self, step: dict) -> None:
        if not self.page:
            raise AutomationError("대상을 고르세요.", step["id"])
        if not step["edits"]:
            raise AutomationError("속성을 추가하거나 이 단계를 지우세요.", step["id"])
        await self.apply_edits(self.page["id"], step["edits"], step["id"])
        self.step_pages[step["id"]] = ([self.page["id"]], True)

    async def add_page(self, step: dict) -> str:
        sid = step["id"]
        if not step.get("collection_id"):
            raise AutomationError("새 페이지를 넣을 데이터베이스를 고르세요.", sid)
        col = await self.get("collection", step["collection_id"])
        if not col or col.get("alive") is False:
            raise AutomationError("데이터베이스를 찾을 수 없습니다.", sid)
        host = await self.get("block", col.get("parent_id"))
        if not host or host.get("alive") is False:
            raise AutomationError("데이터베이스가 휴지통에 있습니다.", sid)
        tpl_id = step.get("template_id")
        if tpl_id:
            tpl = await self.get("block", tpl_id)
            if not tpl or tpl.get("alive") is False:
                raise AutomationError("고른 템플릿이 휴지통에 있습니다.", sid)
            if tpl_id not in (col.get("template_pages") or []):
                raise AutomationError("페이지 템플릿이 올바르지 않습니다.", sid)
        rid = new_id()
        space_id = col.get("space_id") or host.get("space_id") or self.space_id
        await self.push({"pointer": {"table": "block", "id": rid, "spaceId": space_id}, "path": [], "command": "set", "args": {
            "id": rid, "type": "page", "parent_id": col["id"], "parent_table": "collection", "space_id": space_id,
            "alive": True, "created_time": self.now, "created_by_id": self.run_as, "created_by_table": "lit_user",
            "last_edited_time": self.now, "last_edited_by_id": self.run_as, "last_edited_by_table": "lit_user",
        }})
        self.created.append(rid)
        self.step_pages[sid] = ([rid], True)
        if step["edits"]:
            await self.apply_edits(rid, step["edits"], sid)
        if tpl_id:
            self.templates.append((rid, tpl_id))
        return rid

    async def edit_pages(self, step: dict) -> list[str]:
        sid = step["id"]
        src = step.get("source")
        if src:
            if src.get("type") != "step":
                raise AutomationError(FORMULA_MESSAGE, sid)
            targets = [p["id"] for p in await self.resolve({"type": "step", "step": src["step"]}) if p["kind"] == "page"]
        else:
            if not step.get("collection_id"):
                raise AutomationError("이 단계의 데이터베이스를 고르세요.", sid)
            col = await self.get("collection", step["collection_id"])
            if not col or col.get("alive") is False:
                raise AutomationError("데이터베이스를 찾을 수 없습니다.", sid)
            schema = col.get("schema") or {}
            f = step.get("filter")
            targets = []
            for r in await self.rows(col["id"]):
                try:
                    ok = not f or not f.get("filters") or matches_filter(r, f, schema)
                except UnsupportedFilter:
                    raise AutomationError(FILTER_MESSAGE, sid) from None
                if ok:
                    targets.append(r["id"])
        if len(targets) > LIMITS["pages_per_action"]:
            raise AutomationError("자동화가 바꾸는 페이지가 너무 많습니다.", sid)
        if not step["edits"]:
            raise AutomationError("속성을 추가하거나 이 단계를 지우세요.", sid)
        # 실행하는 사람이 열 수 없는 페이지는 실패시키지 않고 건너뛴다
        kept = []
        for pid in targets:
            b = await self.get("block", pid)
            if b and b.get("alive") is not False and await self.can_read(pid):
                kept.append(pid)
        for pid in kept:
            await self.apply_edits(pid, step["edits"], sid)
        self.step_pages[sid] = (kept, False)
        return kept

    async def message(self, refs: list[dict]) -> list:
        return self.rich_of(await self.resolve_all(refs))

    async def notify_targets(self, step: dict) -> list[str]:
        out: list[str] = []
        tg = step["target"]
        if tg["type"] == "users":
            out.extend(tg["user_ids"][:LIMITS["notify_users"]])
            for k in tg.get("dynamic") or []:
                out.extend(p["id"] for p in self._context_parts(k, await self.current_page()) if p["kind"] == "user")
        else:
            page = await self.current_page()
            if not page:
                raise AutomationError("대상을 고르세요.", step["id"])
            col = await self.get("collection", page.get("parent_id")) if page.get("parent_table") == "collection" else None
            prop = ((col or {}).get("schema") or {}).get(tg["property"])
            if not isinstance(prop, dict):
                raise AutomationError("대상 속성이 없습니다.", step["id"])
            v = decode(raw_of(page, tg["property"], prop), prop, page)
            if v["kind"] == "person":
                out.extend(v["ids"])
        return [x for x in dict.fromkeys(out) if x]


async def plan_data_steps(planner: Planner, actions: list[dict]) -> None:
    """데이터 단계를 차례로 계획한다(알림은 호출한 쪽이 따로 보낸다)."""
    for step in actions:
        try:
            if step["type"] == "edit_property":
                await planner.edit_property(step)
            elif step["type"] == "add_page":
                await planner.add_page(step)
            elif step["type"] == "edit_pages":
                await planner.edit_pages(step)
        except AutomationError as e:
            e.step_id = e.step_id or step["id"]
            raise
