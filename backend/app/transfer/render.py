"""스냅숏 → 내보낼 파일들(Markdown & CSV, HTML): 원본 content/render.ts.

스냅숏(snapshot.py)만 읽으므로 스레드에서 돌린다. 스냅숏에 없는 블록(읽을 수 없는 것)은 내보내지 않는다.

원본과 다른 점:
- 데이터베이스는 저장된 값만 낸다: 수식·롤업은 비우고, "현재 보기"여도 보기의 필터·정렬은 적용하지 않는다(서버에
  질의 엔진이 없다). 보이는 속성과 그 순서는 보기를 따르고, 행 순서는 보기의 page_sort → 만든 시각.
- 하위 페이지는 재귀 대신 작업 줄로 내보내고(깊은 페이지 사슬에서 파이썬 재귀 한도에 닿지 않게), 한 페이지 안
  블록 중첩은 `MAX_NESTING`단계까지만 쓴다.
- PDF는 만들지 않는다(화면의 인쇄 내보내기가 맡는다). 댓글 시각은 한국어 모양.
"""
import re
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

import css_inline

from app.transfer.parsectx import safe_href
from app.transfer.snapshot import MEDIA_TYPES, Snapshot, media_source
from app.transfer.table import to_csv

UNTITLED = "제목 없음"
MAX_NESTING = 60
DATABASE_TYPES = ("collection_view", "collection_view_page")
PAGE_LIKE = ("page", "collection_view_page", "collection_view")
ROWLESS_VIEWS = ("form", "dashboard")
ATOMS = ("p", "u", "d", "e", "lm", "g")
_BAD_NAME = re.compile(r'[\\/:*?"<>|#%\x00-\x1f]+')
_MD_ESC = re.compile(r"([*_`~\\])")
_LIST_LINE = re.compile(r"^\s*(- |\d+\. )")


@dataclass
class Options:
    format: str = "markdown"  # markdown | html
    include_subpages: bool = False
    include_files: bool = False
    include_comments: bool = False
    database_view: str = "current"  # current | default
    current_views: dict[str, str] = field(default_factory=dict)
    time_zone: str | None = None
    mail: bool = False  # 메일 본문: 아이콘·제목·커버 없이, 스타일은 태그마다(웹메일이 <style>을 지운다)
    highlight: str | None = None  # HTML에서 이 블록을 빨간 상자로(멘션 메일의 멘션한 곳)


def safe_name(title: str) -> str:
    s = re.sub(r"\s+", " ", _BAD_NAME.sub(" ", title)).strip()[:80].strip()
    return s or UNTITLED


def compact(id_: str) -> str:
    return id_.replace("-", "")


def enc_path(p: str) -> str:
    return "/".join(quote(x, safe="") for x in p.split("/"))


# "1) ", "2. ", "(3) ", "- ", "• ", "가. " 같은 항목 머리
_ITEM = re.compile(r"^((?:\s|&nbsp;)*)((?:\d{1,3}[.)]|\(\d{1,3}\)|[-•·▪■□○●※]|[가-힣][.)]))(?:\s|&nbsp;)+")
_TAG = re.compile(r"<(/?)([a-zA-Z][a-zA-Z0-9]*)[^>]*?(/?)>")


def _balanced(line: str) -> bool:
    depth = 0
    for close, name, selfclose in _TAG.findall(line):
        if name.lower() == "br" or selfclose:
            continue
        depth += -1 if close else 1
        if depth < 0:
            return False
    return depth == 0


def _ln(body: str, size: int) -> str:
    return f'<p class="ln" style="margin:0;font-size:{size}px">{body or "&nbsp;"}</p>'


def _item(marker: str, lines: list[str], size: int) -> str:
    """항목 하나: 머리 칸(줄바꿈 없이 글자 폭만큼) + 글 칸. 글 칸 안의 줄은 모두 같은 위치에서 시작한다.
    둘레 표·칸 스타일(테두리·여백·높이)이 인라인으로 덮이지 않게 직접 0으로 준다."""
    text = hang_lines("<br>".join(lines), size) or "".join(_ln(x, size) for x in lines)
    # background:none은 쓰지 않는다: Outlook PC가 "표시 방식에 문제가 있으면… 웹 브라우저에서" 안내를 띄운다
    cell = f"padding:0;border:0;height:auto;vertical-align:top;font-size:{size}px;line-height:1.65"
    return (f'<table role="presentation" class="li" cellpadding="0" cellspacing="0" border="0"'
            f' style="border-collapse:collapse;border:0;margin:0;width:100%"><tr>'
            f'<td valign="top" style="{cell};white-space:nowrap;width:1%;padding-right:0.3em">{marker}</td>'
            f'<td valign="top" style="{cell}">{text}</td></tr></table>')


def hang_lines(inner: str, size: int = 14) -> str | None:
    """메일 본문: 줄마다 문단으로 나누고, "1) " 같은 항목은 머리와 글을 표의 두 칸으로 나눠
    줄이 바뀌어도 글이 같은 위치에서 시작하게 한다. 항목 밑에 들여 쓴 줄은 그 항목의 글 칸으로 들어가고,
    그 안의 항목은 한 단계 안쪽 항목이 된다(마크다운 목록처럼). 항목이 없으면 None."""
    lines = re.split(r"<br\s*/?>", inner)
    if not any(_ITEM.match(ln) for ln in lines) or not all(_balanced(ln) for ln in lines):
        return None
    out: list[str] = []
    item: tuple[str, list[str]] | None = None  # (머리, 글 줄들)
    for ln in lines:
        m = _ITEM.match(ln)
        lead = bool(re.match(r"(?:\s|&nbsp;)+", ln))
        body = re.sub(r"^(?:\s|&nbsp;)+", "", ln)
        if item and lead and body:
            item[1].append(body)
            continue
        if item:
            out.append(_item(*item, size))
            item = None
        if m:
            item = (m[2], [ln[m.end():]])
        else:
            out.append(_ln(body, size))
    if item:
        out.append(_item(*item, size))
    return "".join(out)


def esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def href(u) -> str:
    return safe_href(u) or ""


def _anns(d) -> list:
    return d[1] if isinstance(d, list) and len(d) > 1 and isinstance(d[1], list) else []


def _text(d) -> str:
    return d[0] if isinstance(d, list) and d and isinstance(d[0], str) else ""


def _rich(v) -> list:
    return [d for d in v if isinstance(d, list) and d] if isinstance(v, list) else []


def plain(v) -> str:
    return "".join(_text(d) for d in _rich(v))


def _is_external_icon(icon: str) -> bool:
    return icon.startswith(("/", "http", "lit-icon"))


def _date_text(v) -> str:
    if not isinstance(v, dict):
        return ""
    start = str(v.get("start_date") or "")
    if v.get("start_time"):
        start += f" {v['start_time']}"
    end = str(v.get("end_date") or "")
    if end and v.get("end_time"):
        end += f" {v['end_time']}"
    return f"{start} → {end}" if end and v.get("type") in ("daterange", "datetimerange") else start


class Renderer:
    def __init__(self, snap: Snapshot, opts: Options):
        self.s = snap
        self.o = opts
        self.files: list[tuple[str, bytes | Path]] = []
        self._paths: set[str] = set()
        self.seen: set[str] = set()
        self.queue: deque[tuple[dict, str]] = deque()
        try:
            self.tz = ZoneInfo(opts.time_zone) if opts.time_zone else timezone.utc
        except Exception:
            self.tz = timezone.utc

    # ------------------------------------------------------------ 이름·글자

    def title(self, b: dict | None) -> str:
        if not b:
            return UNTITLED
        if b.get("type") in DATABASE_TYPES:
            col = self.s.get("collection", b.get("collection_id"))
            return plain((col or {}).get("name")) or UNTITLED
        return plain((b.get("properties") or {}).get("title")) or UNTITLED

    def base_name(self, b: dict) -> str:
        return f"{safe_name(self.title(b))} {compact(b['id'])}"

    def user_name(self, uid) -> str:
        u = self.s.get("lit_user", uid)
        return (u or {}).get("name") or "알 수 없음"

    def atom_text(self, a: list) -> str:
        kind = a[0]
        val = a[1] if len(a) > 1 else None
        if kind == "p":
            return self.title(self.s.block(val))
        if kind == "u":
            return f"@{self.user_name(val)}"
        if kind == "d":
            return _date_text(val)
        if kind == "e":
            return str(val)
        if kind == "lm":
            return str((val or {}).get("title") or (val or {}).get("href") or "") if isinstance(val, dict) else ""
        if kind == "g":
            return "@그룹"
        return ""

    def _atom(self, d) -> list | None:
        return next((a for a in _anns(d) if isinstance(a, list) and a and a[0] in ATOMS), None)

    def inline_md(self, rt) -> str:
        out = []
        for d in _rich(rt):
            anns = _anns(d)
            atom = self._atom(d)
            if atom:
                if atom[0] == "e":
                    out.append(f"${atom[1]}$")
                elif atom[0] == "lm" and isinstance(atom[1] if len(atom) > 1 else None, dict):
                    out.append(f"[{self.atom_text(atom)}]({href(atom[1].get('href'))})")
                else:
                    out.append(self.atom_text(atom))
                continue
            raw = _text(d)
            t = _MD_ESC.sub(r"\\\1", raw)
            if not t.strip():
                out.append(t)
                continue
            lead = t[: len(t) - len(t.lstrip())]
            trail = t[len(t.rstrip()):]
            t = t.strip()
            kinds = {a[0] for a in anns if isinstance(a, list) and a}
            if "c" in kinds:
                t = "`" + raw.strip() + "`"
            if "b" in kinds:
                t = f"**{t}**"
            if "i" in kinds:
                t = f"*{t}*"
            if "s" in kinds:
                t = f"~~{t}~~"
            if "_" in kinds:
                t = f"<u>{t}</u>"
            link = next((a for a in anns if isinstance(a, list) and a and a[0] == "a"), None)
            if link and len(link) > 1 and href(link[1]):
                t = f"[{t}]({href(link[1])})"
            out.append(lead + t + trail)
        return "".join(out)

    def inline_html(self, rt) -> str:
        out = []
        for d in _rich(rt):
            anns = _anns(d)
            atom = self._atom(d)
            if atom:
                out.append(f'<span class="mention">{esc(self.atom_text(atom))}</span>')
                continue
            t = esc(_text(d)).replace("\n", "<br>")
            kinds = {a[0] for a in anns if isinstance(a, list) and a}
            if "c" in kinds:
                t = f"<code>{t}</code>"
            if "b" in kinds:
                t = f"<strong>{t}</strong>"
            if "i" in kinds:
                t = f"<em>{t}</em>"
            if "s" in kinds:
                t = f"<del>{t}</del>"
            if "_" in kinds:
                t = f'<span style="text-decoration:underline">{t}</span>'
            color = next((a for a in anns if isinstance(a, list) and a and a[0] == "h" and len(a) > 1), None)
            if color:
                t = f'<span class="color-{esc(re.sub(r"[^a-z_]", "", str(color[1])))}">{t}</span>'
            link = next((a for a in anns if isinstance(a, list) and a and a[0] == "a" and len(a) > 1), None)
            if link and href(link[1]):
                t = f'<a href="{esc(href(link[1]))}">{t}</a>'
            out.append(t)
        return "".join(out)

    # ------------------------------------------------------------ 데이터베이스

    def export_view(self, b: dict) -> dict | None:
        views = [v for v in (self.s.get("collection_view", vid) for vid in b.get("view_ids") or [])
                 if v and v.get("alive") is not False and v.get("type") not in ROWLESS_VIEWS]
        wanted = self.o.current_views.get(b["id"]) if self.o.database_view == "current" else None
        return next((v for v in views if v["id"] == wanted), None) or (views[0] if views else None)

    def table_data(self, b: dict) -> tuple[list[str], list[dict], dict] | None:
        col = self.s.get("collection", b.get("collection_id"))
        if not col:
            return None
        schema = {k: v for k, v in (col.get("schema") or {}).items() if isinstance(v, dict)}
        view = self.export_view(b)
        fmt = (view or {}).get("format") or {}
        key = {"board": "board_properties", "gallery": "gallery_properties", "list": "list_properties",
               "calendar": "calendar_properties", "timeline": "timeline_properties"}.get((view or {}).get("type"), "table_properties")
        stored = [p for p in fmt.get(key) or [] if isinstance(p, dict) and p.get("property") in schema]
        if self.o.database_view == "current" and view:
            props = ["title", *[p["property"] for p in stored if p.get("visible") is not False and p["property"] != "title"]]
        else:
            listed = [p["property"] for p in stored]
            props = ["title", *[p for p in listed if p != "title"], *[p for p in schema if p != "title" and p not in listed]]
        props = [p for p in dict.fromkeys(props) if p in schema and schema[p].get("type") != "button"]
        order = {rid: i for i, rid in enumerate((view or {}).get("page_sort") or []) if isinstance(rid, str)}
        rows = sorted(self.s.rows_of(col["id"]), key=lambda r: (order.get(r["id"], 10**9), r.get("created_time") or 0))
        return props, rows, schema

    def cell(self, row: dict, pid: str, prop: dict) -> str:
        kind = prop.get("type")
        if kind in ("created_time", "last_edited_time"):
            return self.time_text(row.get(kind))
        if kind in ("created_by", "last_edited_by"):
            return self.user_name(row.get(f"{kind}_id"))
        if kind in ("formula", "rollup"):
            return ""
        value = (row.get("properties") or {}).get(pid)
        parts = []
        for d in _rich(value):
            atom = self._atom(d)
            if atom and atom[0] == "u":
                parts.append(self.user_name(atom[1] if len(atom) > 1 else None))
            elif atom and atom[0] == "p":
                target = self.s.block(atom[1] if len(atom) > 1 else None)
                if target:
                    parts.append(self.title(target))
            elif atom:
                parts.append(self.atom_text(atom))
            else:
                parts.append(_text(d))
        if kind in ("person", "relation"):
            return ", ".join(p for p in parts if p)
        text = "".join(parts)
        return ", ".join(x.strip() for x in text.split(",") if x.strip()) if kind == "multi_select" else text

    def time_text(self, ms) -> str:
        if not isinstance(ms, (int, float)) or ms <= 0:
            return ""
        return datetime.fromtimestamp(ms / 1000, self.tz).strftime("%Y-%m-%d %H:%M")

    def csv_of(self, data) -> str:
        props, rows, schema = data
        out = [[schema[p].get("name") or "" for p in props]]
        out += [[self.cell(r, p, schema[p]) for p in props] for r in rows]
        return to_csv(out)

    # ------------------------------------------------------------ 파일·경로

    def add_file(self, path: str, data: bytes | Path) -> None:
        if path not in self._paths:
            self._paths.add(path)
            self.files.append((path, data))

    def media_src(self, b: dict, dir_: str) -> str:
        src = media_source(b)
        if self.o.include_files and src in self.s.files:
            name, path = self.s.files[src]
            m = re.search(r"\.[^./]{1,10}$", name)
            ext = m.group(0) if m else ""
            rel = f"{dir_}{safe_name(name[: len(name) - len(ext)])}{ext}"
            self.add_file(rel, path)
            return rel
        return src

    def node_path(self, b: dict, dir_: str) -> str:
        if self.o.format == "markdown":
            return f"{dir_}{self.base_name(b)}.{'csv' if b.get('type') in DATABASE_TYPES else 'md'}"
        return f"{dir_}{self.base_name(b)}.html"

    def export_node(self, b: dict, dir_: str) -> str:
        """`b`를 나중에 내보내도록 줄에 넣고 그 파일 경로를 돌려준다."""
        path = self.node_path(b, dir_)
        if b["id"] not in self.seen:
            self.seen.add(b["id"])
            self.queue.append((b, dir_))
        return path

    @staticmethod
    def rel(from_dir: str, target: str) -> str:
        return target[len(from_dir):] if target.startswith(from_dir) else target

    def run(self, root: dict) -> str:
        root_path = self.export_node(root, "")
        while self.queue:
            b, dir_ = self.queue.popleft()
            self._write_node(b, dir_)
        return root_path

    def _write_node(self, b: dict, dir_: str) -> None:
        path = self.node_path(b, dir_)
        if b.get("type") in DATABASE_TYPES:
            self._write_database(b, dir_, path)
            return
        child_dir = f"{dir_}{self.base_name(b)}/"
        kids = self.s.children(b)
        if self.o.format == "markdown":
            body = self.markdown(kids, child_dir, "", 0)
            text = re.sub(r"\n{3,}", "\n\n", f"# {self.title(b)}\n\n{body}").rstrip() + "\n"
            self.add_file(path, text.encode("utf-8"))
        else:
            body = self.html(kids, child_dir, 0)
            self.add_file(path, self.document(self.title(b), self.article(b, body)).encode("utf-8"))

    def _write_database(self, b: dict, dir_: str, path: str) -> None:
        data = self.table_data(b)
        name = self.base_name(b)
        links: dict[str, str] = {}
        if data and self.o.include_subpages:
            for row in data[1]:
                if self.o.format == "markdown" and not self.s.children(row):
                    continue
                links[row["id"]] = self.export_node(row, f"{dir_}{name}/")
        if self.o.format == "markdown":
            self.add_file(path, (self.csv_of(data) if data else "").encode("utf-8"))  # to_csv\uac00 BOM\uc744 \ubd99\uc778\ub2e4(\uc5d1\uc140)
            return
        table = self.table_html(b, data, lambda rid: enc_path(self.rel(dir_, links[rid])) if rid in links else None, False) if data else ""
        self.add_file(path, self.document(self.title(b), self.article(b, table)).encode("utf-8"))

    # ------------------------------------------------------------ Markdown

    def markdown(self, blocks: list[dict], child_dir: str, indent: str, depth: int) -> str:
        if depth > MAX_NESTING:
            return ""
        out: list[str] = []
        num = 0
        page_dir = re.sub(r"[^/]+/$", "", child_dir)
        for b in blocks:
            btype = b.get("type")
            if btype != "numbered_list":
                num = 0
            props = b.get("properties") or {}
            t = self.inline_md(props.get("title"))
            kids = self.s.children(b)

            def sub(ind: str) -> str:
                return ("\n" + self.markdown(kids, child_dir, ind, depth + 1)) if kids else ""

            line = ""
            if btype == "text":
                line = indent + t.replace("\n", f"  \n{indent}") + sub(indent + "    ")
            elif btype in ("header", "sub_header", "sub_sub_header", "header_4"):
                line = indent + "#" * {"header": 1, "sub_header": 2, "sub_sub_header": 3, "header_4": 4}[btype] + " " + t
            elif btype in ("bulleted_list", "toggle"):
                line = f"{indent}- {t}{sub(indent + '    ')}"
            elif btype == "numbered_list":
                num += 1
                line = f"{indent}{num}. {t}{sub(indent + '    ')}"
            elif btype == "to_do":
                mark = "x" if plain(props.get("checked")) == "Yes" else " "
                line = f"{indent}- [{mark}] {t}{sub(indent + '    ')}"
            elif btype == "quote":
                line = f"{indent}> " + t.replace("\n", f"\n{indent}> ")
                if kids:
                    line += "\n" + "\n".join(f"{indent}> {ln}" for ln in self.markdown(kids, child_dir, "", depth + 1).split("\n"))
            elif btype == "callout":
                icon = str((b.get("format") or {}).get("page_icon") or "")
                head = f"{icon} " if icon and not _is_external_icon(icon) else ""
                inner = f"\n{self.markdown(kids, child_dir, indent, depth + 1)}\n" if kids else ""
                line = f"{indent}<aside>\n{indent}{head}{t}\n{inner}{indent}</aside>"
            elif btype == "code":
                lang = plain(props.get("language")) or "Plain Text"
                tag = "" if lang == "Plain Text" else re.sub(r"\s+", "", lang.lower())
                line = f"{indent}```{tag}\n{plain(props.get('title'))}\n{indent}```"
            elif btype == "equation":
                line = f"{indent}$$\n{indent}{plain(props.get('title'))}\n{indent}$$"
            elif btype == "divider":
                line = f"{indent}---"
            elif btype in MEDIA_TYPES:
                src = self.media_src(b, child_dir)
                cap = self.inline_md(props.get("caption"))
                target = enc_path(self.rel(page_dir, src)) if src.startswith(child_dir) else (href(src) or "")
                if btype == "image":
                    line = f"{indent}![{cap}]({target})"
                else:
                    line = f"{indent}[{cap or src.split('/')[-1] or btype}]({target})"
            elif btype in ("bookmark", "embed"):
                src = href(plain(props.get("source")) or (b.get("format") or {}).get("display_source") or "")
                line = f"{indent}[{self.inline_md(props.get('caption')) or src}]({src})" if src else ""
            elif btype == "table":
                order = [c for c in (b.get("format") or {}).get("table_block_column_order") or [] if isinstance(c, str)]
                rows = [r for r in kids if r.get("type") == "table_row"]
                if order and rows:
                    cells = [[self.inline_md((r.get("properties") or {}).get(c)).replace("|", "\\|").replace("\n", "<br>")
                              for c in order] for r in rows]
                    lines = [f"| {' | '.join(cells[0])} |", f"| {' | '.join('---' for _ in order)} |",
                             *[f"| {' | '.join(r)} |" for r in cells[1:]]]
                    line = "\n".join(indent + ln for ln in lines)
            elif btype == "column_list":
                line = "\n\n".join(self.markdown(self.s.children(c), child_dir, indent, depth + 1) for c in kids)
            elif btype in PAGE_LIKE:
                title = self.title(b)
                if self.o.include_subpages or btype == "collection_view":
                    p = self.export_node(b, child_dir)
                    line = f"{indent}[{title}]({enc_path(self.rel(page_dir, p))})"
                else:
                    line = f"{indent}{title}"
            elif btype in ("alias", "link_to_page"):
                target = self.s.block(((b.get("format") or {}).get("alias_pointer") or {}).get("id"))
                line = f"{indent}{self.title(target)}" if target else ""
            elif btype == "transclusion_reference":
                src = self.s.block(((b.get("format") or {}).get("transclusion_reference_pointer") or {}).get("id"))
                if src and f"sync:{src['id']}" not in self.seen:
                    self.seen.add(f"sync:{src['id']}")
                    line = self.markdown(self.s.children(src), child_dir, indent, depth + 1)
            elif btype == "transclusion_container":
                line = self.markdown(kids, child_dir, indent, depth + 1)
            elif btype in ("table_of_contents", "breadcrumb", "button", "table_row"):
                pass
            else:
                line = indent + t if t else ""
            if line == "" and btype == "text":
                out.append("")
            elif line:
                out.append(line)
        s = ""
        for i, ln in enumerate(out):
            if i == 0:
                s = ln
            else:
                s += ("\n" if _LIST_LINE.match(ln) and _LIST_LINE.match(out[i - 1]) else "\n\n") + ln
        return s

    # ------------------------------------------------------------ HTML

    def html(self, blocks: list[dict], child_dir: str, depth: int) -> str:
        if depth > MAX_NESTING:
            return ""
        out: list[str] = []
        page_dir = re.sub(r"[^/]+/$", "", child_dir)
        i = 0
        while i < len(blocks):
            b = blocks[i]
            btype = b.get("type")
            if btype in ("bulleted_list", "numbered_list", "to_do"):
                tag = "ol" if btype == "numbered_list" else "ul"
                items = []
                while i < len(blocks) and blocks[i].get("type") == btype:
                    it = blocks[i]
                    kids = self.s.children(it)
                    check = ""
                    if btype == "to_do":
                        on = " checked" if plain((it.get("properties") or {}).get("checked")) == "Yes" else ""
                        check = f'<input type="checkbox" disabled{on}> '
                    inner = self.html(kids, child_dir, depth + 1) if kids else ""
                    body = f"{check}{self.inline_html((it.get('properties') or {}).get('title'))}{self.block_comments(it)}{inner}"
                    items.append(f"<li>{self.boxed(body) if it.get('id') == self.o.highlight else body}</li>")
                    i += 1
                cls = ' class="to-do-list"' if btype == "to_do" else ""
                out.append(f"<{tag}{cls}>{''.join(items)}</{tag}>")
                continue
            start = len(out)
            props = b.get("properties") or {}
            t = self.inline_html(props.get("title"))
            kids = self.s.children(b)
            inner = self.html(kids, child_dir, depth + 1) if kids else ""
            al = (b.get("format") or {}).get("block_text_align")  # 글 정렬(가운데·오른쪽)
            al = f' style="text-align:{al}"' if al in ("center", "right") else ""
            if btype == "text":
                para = (hang_lines(t, 15) if self.o.mail and not al else None) or f"<p{al}>{t or '<br>'}</p>"
                out.append(para + (f'<div class="indented">{inner}</div>' if kids else ""))
            elif btype in ("header", "sub_header", "sub_sub_header", "header_4"):
                n = {"header": 1, "sub_header": 2, "sub_sub_header": 3, "header_4": 4}[btype]
                out.append(f"<h{n}{al}>{t}</h{n}>")
            elif btype == "toggle":
                out.append(f"<details open><summary>{t}</summary>{inner}</details>")
            elif btype == "quote":
                out.append(f"<blockquote>{f'<div{al}>{t}</div>' if al else t}{inner}</blockquote>")
            elif btype == "callout":
                icon = str((b.get("format") or {}).get("page_icon") or "💡")
                out.append(f'<figure class="callout"><div class="icon">{esc("💡" if _is_external_icon(icon) else icon)}</div><div>{t}{inner}</div></figure>')
            elif btype == "code":
                lang = plain(props.get("language")) or "Plain Text"
                out.append(f'<pre class="code"><code class="language-{esc(re.sub(r"\s+", "-", lang.lower()))}">{esc(plain(props.get("title")))}</code></pre>')
            elif btype == "equation":
                out.append(f'<figure class="equation">{esc(plain(props.get("title")))}</figure>')
            elif btype == "divider":
                out.append("<hr>")
            elif btype == "image":
                src = self.media_src(b, child_dir)
                target = enc_path(self.rel(page_dir, src)) if src.startswith(child_dir) else href(src)
                cap = self.inline_html(props.get("caption"))
                if target:
                    out.append(f'<figure class="image"><img src="{esc(target)}">' + (f"<figcaption>{cap}</figcaption>" if cap else "") + "</figure>")
            elif btype in ("video", "audio", "file", "pdf", "bookmark", "embed"):
                if btype in ("bookmark", "embed"):
                    raw = plain(props.get("source")) or str((b.get("format") or {}).get("display_source") or "")
                    target = href(raw)
                else:
                    raw = self.media_src(b, child_dir)
                    target = enc_path(self.rel(page_dir, raw)) if raw.startswith(child_dir) else href(raw)
                if target:
                    out.append(f'<figure class="bookmark"><a href="{esc(target)}">{esc(plain(props.get("caption")) or raw)}</a></figure>')
            elif btype == "table":
                out.append(self.simple_table(b, kids))
            elif btype == "column_list":
                cols = "".join(f'<div class="column">{self.html(self.s.children(c), child_dir, depth + 1)}</div>' for c in kids)
                out.append(f'<div class="column-list">{cols}</div>')
            elif btype in PAGE_LIKE:
                title = esc(self.title(b))
                icon = str((b.get("format") or {}).get("page_icon") or "")
                if btype == "collection_view" and b.get("collection_id"):
                    out.append(self.inline_database(b, child_dir))
                elif self.o.include_subpages:
                    link = enc_path(self.rel(page_dir, self.export_node(b, child_dir)))
                    icon_html = f'<span class="icon">{esc(icon)}</span>' if icon and not _is_external_icon(icon) else ""
                    out.append(f'<figure class="link-to-page"><a href="{esc(link)}">{icon_html}{title}</a></figure>')
                else:
                    out.append(f'<p class="link-to-page">📄 {title}</p>')
            elif btype in ("alias", "link_to_page"):
                target = self.s.block(((b.get("format") or {}).get("alias_pointer") or {}).get("id"))
                if target:
                    out.append(f'<p class="link-to-page">{esc(self.title(target))}</p>')
            elif btype == "transclusion_reference":
                src = self.s.block(((b.get("format") or {}).get("transclusion_reference_pointer") or {}).get("id"))
                if src and f"sync:{src['id']}" not in self.seen:
                    self.seen.add(f"sync:{src['id']}")
                    out.append(self.html(self.s.children(src), child_dir, depth + 1))
            elif btype == "transclusion_container":
                out.append(inner)
            elif btype in ("table_of_contents", "breadcrumb", "button", "table_row"):
                pass
            elif t:
                out.append(f"<p>{t}</p>")
            comments = self.block_comments(b)
            if comments:
                out.append(comments)
            if b.get("id") == self.o.highlight and len(out) > start:
                out[start:] = [self.boxed("\n".join(out[start:]))]
            i += 1
        return "\n".join(out)

    @staticmethod
    def boxed(inner: str) -> str:
        """빨간 상자(멘션 메일에서 멘션한 블록). 웹메일이 <style>을 지우므로 스타일은 태그에."""
        return ('<div style="border:2px solid #e03e3e;border-radius:8px;background:#fff6f6;padding:6px 14px 8px;margin:12px 0">'
                '<div style="font-size:11px;line-height:1.6;font-weight:700;color:#d23b3b">멘션한 곳</div>'
                f'{inner}</div>')

    def inline_database(self, b: dict, child_dir: str) -> str:
        data = self.table_data(b)
        if not data:
            return ""
        page_dir = re.sub(r"[^/]+/$", "", child_dir)
        links: dict[str, str] = {}
        if self.o.include_subpages:
            for row in data[1]:
                links[row["id"]] = enc_path(self.rel(page_dir, self.export_node(row, f"{child_dir}{self.base_name(b)}/")))
        return self.table_html(b, data, links.get, True)

    def table_html(self, b: dict, data, link_of, inline: bool) -> str:
        props, rows, schema = data
        head = "".join(f"<th>{esc(schema[p].get('name') or '')}</th>" for p in props)
        body = []
        for r in rows:
            cells = []
            for p in props:
                text = esc(self.cell(r, p, schema[p]))
                link = link_of(r["id"]) if p == "title" else None
                cells.append(f'<td><a href="{esc(link)}">{text or UNTITLED}</a></td>' if link else f"<td>{text}</td>")
            body.append(f"<tr>{''.join(cells)}</tr>")
        title = f'<h4 class="collection-title">{esc(self.title(b))}</h4>' if inline else ""
        return (f'<div class="collection-content">{title}<table class="collection-content"><thead><tr>{head}</tr></thead>'
                f"<tbody>{''.join(body)}</tbody></table></div>")

    # ------------------------------------------------------------ 댓글·문서

    def comment_time(self, ms) -> str:
        if not isinstance(ms, (int, float)) or ms <= 0:
            return ""
        t = datetime.fromtimestamp(ms / 1000, self.tz)
        return f"{t.year}. {t.month}. {t.day}. {t.hour:02d}:{t.minute:02d}"

    def discussions(self, ids) -> str:
        out = []
        for did in ids or []:
            d = self.s.get("discussion", did)
            if not d or d.get("alive") is False or d.get("property_id"):
                continue  # 속성 값 댓글 스레드는 내보내지 않는다
            comments = [c for c in (self.s.get("comment", cid) for cid in d.get("comments") or []) if c and c.get("alive") is not False]
            if not comments:
                continue
            context = plain(d.get("context"))
            parts = [f'<div class="discussion{" resolved" if d.get("resolved") else ""}">']
            if context:
                parts.append(f'<div class="discussion-context">{esc(context)}</div>')
            for c in comments:
                parts.append(f'<div class="comment"><div class="comment-header"><span class="comment-author">{esc(self.user_name(c.get("created_by_id")))}</span>'
                             f'<span class="comment-time">{esc(self.comment_time(c.get("created_time")))}</span></div>'
                             f'<div class="comment-body">{self.inline_html(c.get("text"))}</div></div>')
            if d.get("resolved"):
                parts.append('<div class="discussion-resolved">해결됨</div>')
            parts.append("</div>")
            out.append("".join(parts))
        return "".join(out)

    def block_comments(self, b: dict) -> str:
        if not self.o.include_comments or self.o.format != "html" or not b.get("discussions"):
            return ""
        html = self.discussions(b.get("discussions"))
        return f'<aside class="block-comments">{html}</aside>' if html else ""

    def simple_table(self, b: dict, kids: list[dict]) -> str:
        """표 블록: 칸 너비와 열·행·칸 색(뒤가 앞을 덮는다, 글자색·배경색 따로)을 화면처럼 옮긴다."""
        fmt = b.get("format") or {}
        order = [c for c in fmt.get("table_block_column_order") or [] if isinstance(c, str)]
        col_header, row_header = bool(fmt.get("table_block_column_header")), bool(fmt.get("table_block_row_header"))
        col_fmt = fmt.get("table_block_column_format") if isinstance(fmt.get("table_block_column_format"), dict) else {}

        def of(d, key: str):
            return d.get(key) if isinstance(d, dict) else None

        def width(c: str) -> float:
            w = of(col_fmt.get(c), "width")
            return w if isinstance(w, (int, float)) and 0 < w < 5000 else 120

        def classes(colors: list) -> str:
            text = bg = None
            for c in colors:
                if isinstance(c, str) and c != "default" and re.fullmatch(r"[a-z]+(_background)?", c):
                    if c.endswith("_background"):
                        bg = c
                    else:
                        text = c
            names = " ".join(f"color-{c}" for c in (text, bg) if c)
            return f' class="{names}"' if names else ""

        total = sum(width(c) for c in order) or 1
        body = ""
        for ri, r in enumerate(k for k in kids if k.get("type") == "table_row"):
            rf = r.get("format") or {}
            cells = ""
            for ci, c in enumerate(order):
                tag = "th" if (col_header and ri == 0) or (row_header and ci == 0) else "td"
                cls = classes([of(col_fmt.get(c), "color"), rf.get("block_color"), of(of(rf.get("cell_format"), c), "color")])
                w = f' style="width:{width(c) / total * 100:.2f}%"' if ri == 0 else ""
                text = self.inline_html((r.get('properties') or {}).get(c))
                cells += f"<{tag}{cls}{w}>{(hang_lines(text) if self.o.mail else None) or text}</{tag}>"
            body += f"<tr>{cells}</tr>"
        # 좁은 화면(휴대폰 메일)에서는 줄어들도록 화면 너비까지만, 칸은 비율로
        cols = "".join(f'<col style="width:{width(c) / total * 100:.2f}%">' for c in order)
        return (f'<table class="simple-table" style="width:100%;max-width:{total:g}px;table-layout:fixed">'
                f"<colgroup>{cols}</colgroup><tbody>{body}</tbody></table>")

    def article(self, b: dict, body: str) -> str:
        if self.o.mail:
            return f'<article class="page" id="{esc(b["id"])}"><div class="page-body">{body}</div></article>'
        fmt = b.get("format") or {}
        icon = str(fmt.get("page_icon") or "")
        cover = str(fmt.get("page_cover") or "")
        icon_html = ""
        if icon and not icon.startswith("lit-icon"):
            icon_html = (f'<div class="page-icon"><img src="{esc(icon)}" style="width:78px;height:78px;object-fit:cover;border-radius:6px"></div>'
                         if icon.startswith(("/", "http")) and href(icon) else f'<div class="page-icon">{esc(icon)}</div>')
        cover_html = f'<img class="page-cover" src="{esc(cover)}" alt="">' if re.match(r"^(https?:|/)", cover) and href(cover) else ""
        page_comments = self.discussions(b.get("discussions")) if self.o.include_comments else ""
        comments_html = f'<div class="page-comments">{page_comments}</div>' if page_comments else ""
        return (f'{cover_html}<article class="page" id="{esc(b["id"])}"><header>{icon_html}<h1 class="page-title">{esc(self.title(b))}</h1>'
                f'</header>{comments_html}<div class="page-body">{body}</div></article>')

    def document(self, title: str, articles: str) -> str:
        css = EXPORT_CSS + MAIL_CSS if self.o.mail else EXPORT_CSS
        doc = (f'<!doctype html>\n<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
               f"<title>{esc(title)}</title><style>{css}</style></head>\n<body>{articles}</body></html>\n")
        return css_inline.inline(doc) if self.o.mail else doc


def flatten_paths(files: list[tuple[str, bytes | Path]]) -> list[tuple[str, bytes | Path]]:
    """폴더 없이: 파일 이름만, 겹치면 " (2)", " (3)"…을 붙인다."""
    used: set[str] = set()
    next_n: dict[str, int] = {}  # 겹친 이름 → 다음에 붙여 볼 번호
    out = []
    for path, data in files:
        name = path.split("/")[-1]
        if name in used:
            base = name
            dot = base.rfind(".")
            stem, ext = (base[:dot], base[dot:]) if dot > 0 else (base, "")
            n = next_n.get(base, 2)
            while f"{stem} ({n}){ext}" in used:
                n += 1
            next_n[base] = n + 1
            name = f"{stem} ({n}){ext}"
        used.add(name)
        out.append((name, data))
    return out


def export_tree(snap: Snapshot, root_id: str, opts: Options) -> tuple[list[tuple[str, bytes | Path]], str] | None:
    """페이지·데이터베이스 하나와(하위 페이지 포함이면) 그 아래 → (파일들, 뿌리 파일 경로). 읽을 수 없으면 None."""
    root = snap.block(root_id)
    if not root:
        return None
    r = Renderer(snap, opts)
    root_path = r.run(root)
    return r.files, root_path


EXPORT_CSS = """
html{-webkit-print-color-adjust:exact;print-color-adjust:exact}
body{margin:0;color:rgb(44,44,43);font-family:ui-sans-serif,-apple-system,BlinkMacSystemFont,"Segoe UI","Apple SD Gothic Neo","Malgun Gothic",Helvetica,Arial,sans-serif,"Segoe UI Emoji";line-height:1.5;font-size:16px}
article.page{max-width:720px;margin:0 auto;padding:80px 96px 120px}
.page-cover{width:100%;height:30vh;max-height:280px;object-fit:cover;display:block}
.page-icon{font-size:78px;line-height:1.1;margin-bottom:4px}
h1.page-title{font-size:40px;font-weight:700;line-height:1.2;margin:8px 0 24px}
h1{font-size:30px;font-weight:600;margin:32px 0 4px;line-height:1.3}
h2{font-size:24px;font-weight:600;margin:22px 0 1px;line-height:1.3}
h3{font-size:20px;font-weight:600;margin:16px 0 1px;line-height:1.3}
h4{font-size:16px;font-weight:600;margin:12px 0 1px}
p{margin:2px 0;min-height:1.5em;white-space:pre-wrap}
ul,ol{margin:2px 0;padding-inline-start:1.7em}
ul.to-do-list{list-style:none;padding-inline-start:4px}
ul.to-do-list input{margin-right:8px}
blockquote{margin:6px 0;padding:0 14px;border-left:3px solid currentColor}
figure{margin:6px 0}
figure.callout{display:flex;gap:10px;padding:16px 16px 16px 12px;border-radius:10px;background:rgb(249,248,247)}
figure.callout .icon{font-size:20px;line-height:1.3}
pre.code{background:rgb(247,246,243);border-radius:10px;padding:32px 16px 32px 32px;font-size:85%;white-space:pre-wrap;font-family:"SFMono-Regular",Menlo,Consolas,monospace;tab-size:2}
code{font-family:"SFMono-Regular",Menlo,Consolas,monospace;background:rgba(135,131,120,.15);color:#eb5757;border-radius:4px;font-size:85%;padding:.2em .4em}
pre code{background:none;color:inherit;padding:0;font-size:inherit}
hr{border:none;border-top:1px solid rgba(55,53,47,.16);margin:12px 0}
img{max-width:100%}
figcaption{font-size:14px;color:rgba(55,53,47,.65);margin-top:6px}
table{border-collapse:collapse;margin:8px 0}
td,th{border:1px solid rgb(233,233,231);padding:6px 8px;text-align:left;vertical-align:top;font-size:14px;height:21px}
th{background:rgb(247,246,243);font-weight:500}
.collection-title{margin:16px 0 6px}
.column-list{display:flex;gap:46px}.column{flex:1;min-width:0}
.link-to-page a{color:inherit;text-decoration:underline;text-decoration-color:rgba(55,53,47,.4)}
.link-to-page .icon{margin-right:6px}
.mention{color:rgba(55,53,47,.65)}
a{color:inherit}
.indented{padding-inline-start:1.5em}
details summary{cursor:pointer}
.color-gray{color:rgb(120,119,116)}.color-brown{color:rgb(159,107,83)}.color-orange{color:rgb(217,115,13)}.color-yellow{color:rgb(203,145,47)}.color-green{color:rgb(68,131,97)}.color-blue{color:rgb(51,126,169)}.color-purple{color:rgb(144,101,176)}.color-pink{color:rgb(193,76,138)}.color-red{color:rgb(212,76,71)}
[class$="_background"]{border-radius:3px}
.color-yellow_background{background:rgb(251,243,219)}.color-gray_background{background:rgb(241,241,239)}.color-blue_background{background:rgb(231,243,248)}.color-red_background{background:rgb(253,235,236)}.color-green_background{background:rgb(237,243,236)}
.color-brown_background{background:rgb(244,238,238)}.color-orange_background{background:rgb(251,236,221)}.color-purple_background{background:rgb(244,240,247)}.color-pink_background{background:rgb(249,238,243)}
@media print{article.page{padding:0;max-width:none}.page-cover{height:160px}a{text-decoration:none}}
.page-comments{margin:0 0 20px}
.block-comments{margin:4px 0 10px 0;padding:8px 12px;border-left:2px solid rgba(255,203,0,.8);background:rgba(255,203,0,.08);border-radius:4px;font-size:14px}
.discussion+.discussion{margin-top:10px;padding-top:10px;border-top:1px solid rgba(55,53,47,.09)}
.discussion-context{color:rgba(55,53,47,.65);border-left:3px solid rgba(255,203,0,.8);padding-left:8px;margin-bottom:6px}
.comment+.comment{margin-top:6px}
.comment-author{font-weight:600}
.comment-time{color:rgba(55,53,47,.5);font-size:12px;margin-left:6px}
.comment-body{white-space:pre-wrap}
.discussion-resolved{color:rgba(55,53,47,.5);font-size:12px;margin-top:4px}
"""

# 메일 본문은 받는 쪽 화면 폭에 맞춰 여백을 줄인다(Options.mail).
# 웹메일은 <body> 스타일을 버리고 칸에 자기 글꼴(굴림 등)을 씌워서, 글꼴·색을 요소마다 직접 준다.
# Pretendard: 받는 쪽에 설치돼 있거나 웹 글꼴을 받는 메일 프로그램에서만(Outlook PC는 설치돼 있어야), 아니면 맑은 고딕
MAIL_FONT = '"Pretendard","Pretendard Variable","맑은 고딕","Malgun Gothic","Apple SD Gothic Neo",-apple-system,"Segoe UI",sans-serif'
MAIL_FONT_CSS = "https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/static/pretendard.min.css"
MAIL_CSS = """
article.page{max-width:none;margin:0;padding:0;font-size:15px;line-height:1.65;color:rgb(55,53,47)}
article.page p,article.page li,article.page td,article.page th,article.page div,article.page span,article.page strong,article.page h1,article.page h2,article.page h3{font-family:%(font)s}
p,li{font-size:15px;line-height:1.65;color:rgb(55,53,47)}
table{margin:10px 0 18px;border:1px solid rgb(218,217,214)}
td,th{padding:9px 12px;border:1px solid rgb(218,217,214);font-size:14px;line-height:1.65;color:rgb(55,53,47)}
th{background:rgb(240,242,245);font-weight:700;color:rgb(37,37,36);vertical-align:middle}
.ln{margin:0;min-height:0}
td .ln,th .ln{font-size:14px}
pre code{background:rgb(247,246,243)}
""" % {"font": MAIL_FONT}
# 위 pre code: 내보내기 CSS의 background:none 대신 코드 블록 바탕색 그대로(background:none이면 Outlook PC가 안내를 띄운다)
