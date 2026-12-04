"""파일 하나 또는 내보내기 모양의 ZIP → 페이지·데이터베이스 명세: 원본 import.ts의 pageFromText·zipSpecs·zipPageSpec.

ZIP 안의 그림은 여기서 저장하지 않는다(이 코드는 스레드에서 돈다). 그림 자리에 `zip-image:<번호>` 표를 남기고
`images`에 (표, 경로, 바이트)를 모아 두면, 부르는 쪽이 이벤트 루프에서 파일 저장소에 넣은 뒤 `replace_image_urls`로
주소를 바꿔 끼운다.
"""
import re
from collections import defaultdict
from urllib.parse import unquote

from app.records.store import new_id
from app.transfer.htmlin import parse_html
from app.transfer.markdown import parse_markdown, plain_text_blocks
from app.transfer.parsectx import ParseCtx
from app.transfer.table import parse_table, rows_to_db
from app.transfer.ziputil import ZipBudget, ZipEntry, ZipError, read_zip

UNTITLED = "제목 없음"
TEXT_EXTS = ("md", "markdown", "txt", "html", "htm", "csv", "tsv")
PAGE_EXT = re.compile(r"\.(md|markdown|txt|html?|csv|tsv)$", re.IGNORECASE)
IMAGE_EXT = re.compile(r"\.(png|jpe?g|gif|webp|bmp|avif)$", re.IGNORECASE)  # SVG는 스크립트를 품을 수 있어 받지 않는다
IMAGE_TOKEN = "zip-image:"
MAX_IMAGES = 1000
MAX_PAGE_DEPTH = 8  # 링크·폴더로 이어진 하위 페이지 단계. 더 깊은 것은 남은 폴더 페이지 아래로 모인다
_ROW_PROP_LINE = re.compile(r"^[^:\n]{1,40}: .*")
_HEX32 = re.compile(r"[0-9a-f]{32}", re.IGNORECASE)  # 내보내기 이름 끝의 " <id>"(정규식 탐색 대신 끝 33자만 본다)
_LINK_HREF = re.compile(r"\]\(((?:[^()\n]|\([^()\n]{0,500}\)){1,2000})\)")  # [글](주소), 주소 안 괄호 한 겹까지
_ROW_PAGE = re.compile(r"\.(md|markdown|html?)$", re.IGNORECASE)


def ext_of(name: str) -> str:
    m = re.search(r"\.([^./]+)$", name)
    return m.group(1).lower() if m else ""


def title_from_file_name(name: str) -> str:
    """"회의록 1a2b…(32자).md" → "회의록"."""
    base = re.sub(r"\.[^.]+$", "", name.split("/")[-1]).removesuffix("_all")  # "목록 <id>_all.csv": _all 먼저
    tail = base[-32:]
    if len(base) > 32 and _HEX32.fullmatch(tail) and base[-33].isspace():
        base = base[:-32].rstrip()
    return base.strip()[:200] or UNTITLED


def decode_text(data: bytes) -> str:
    """UTF-8(BOM 포함)·UTF-16, 그래도 안 되면 CP949(윈도우 한국어 메모장)."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    if data[:3] == b"\xef\xbb\xbf":
        data = data[3:]
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    try:
        return data.decode("cp949")
    except UnicodeDecodeError:
        return data.decode("utf-8", errors="replace")


def page_from_text(name: str, text: str, ctx: ParseCtx, csv_types: dict[int, str] | None = None) -> dict:
    """글 파일 하나 → 페이지(또는 데이터베이스 페이지) 명세. 표가 너무 크면 TableTooLarge."""
    ext = ext_of(name) or "md"
    title = title_from_file_name(name)
    if ext in ("csv", "tsv"):
        db = rows_to_db(title, parse_table(text, ext), csv_types)
        ctx.spend(1 + len(db["rows"]))
        return {"type": "collection_view_page", "db": db}
    ctx.spend()
    if ext in ("html", "htm"):
        t, blocks = parse_html(text, ctx)
    elif ext == "txt":
        t, blocks = None, plain_text_blocks(text, ctx)
    else:
        t, blocks = parse_markdown(text, ctx)
    return {"type": "page", "text": (t or title)[:2000], "children": blocks}


def _dir_of(path: str) -> str:
    i = path.rfind("/")
    return "" if i < 0 else path[: i + 1]


def _resolve_rel(from_dir: str, href: str) -> str | None:
    h = href.split("#")[0].split("?")[0].strip()
    if not h or re.match(r"^[a-zA-Z][a-zA-Z0-9+.\-]*:", h) or h.startswith("/"):
        return None
    h = unquote(h)
    out: list[str] = []
    for p in (from_dir + h).replace("\\", "/").split("/"):
        if p in ("", "."):
            continue
        if p == "..":
            if out:
                out.pop()
        else:
            out.append(p)
    return "/".join(out)


def _child_dirs(path: str) -> tuple[str, ...]:
    """페이지 파일의 하위 폴더 후보. 예전 내보내기는 "제목 <id>/", 지금 노션 내보내기는 폴더에 ID를 안 붙여 "제목/"."""
    d = _dir_of(path)
    base = re.sub(r"\.[^.]+$", "", path[len(d):])
    if path.lower().endswith(".csv"):
        base = base.removesuffix("_all")
    short = base[:-32].rstrip() if len(base) > 33 and _HEX32.fullmatch(base[-32:]) and base[-33].isspace() else base
    return tuple(dict.fromkeys((d + base + "/", d + short + "/")))


def _row_key(title: str) -> str:
    """행 제목 ↔ 행 페이지 파일 이름 짝짓기 열쇠. 노션은 파일 이름에서 "."·":"·"/" 등을 빈칸으로 바꾸고 빈 제목은 "제목 없음"으로 쓴다."""
    key = re.sub(r"[^\w]+", " ", title).strip().lower()
    return "" if key in ("제목 없음", "untitled") else key


def _norm_value(v: object) -> str:
    """행 페이지의 "속성: 값" 글과 CSV에서 읽은 값을 견주려고 같은 모양으로("14,003,118" == 14003118)."""
    if isinstance(v, dict):
        v = next(iter(v.values()), "")
    if isinstance(v, (list, tuple)):
        v = ",".join(map(str, v))
    if isinstance(v, bool):
        v = "yes" if v else "no"
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return re.sub(r"[^\w.\-]", "", str(v)).lower()


def _compact(block_id: str) -> str:
    return block_id.replace("-", "")


class ZipImport:
    """한 ZIP 안의 페이지들을 명세로. 모든 페이지가 같은 블록 예산(`budget`)을 쓴다."""

    def __init__(self, entries: list[ZipEntry], budget: list[int]):
        self.entries = {e.name: e for e in entries}
        self.budget = budget
        self.ids = {k: new_id() for k in self.entries if PAGE_EXT.search(k)}
        self.consumed: set[str] = set()
        self.images: list[tuple[str, str, bytes]] = []  # (표, 경로, 바이트)
        self._image_tokens: dict[str, str] = {}
        self.by_dir: dict[str, list[str]] = defaultdict(list)
        for k in sorted(self.ids):
            self.by_dir[_dir_of(k)].append(k)
        # 폴더 없이 모든 파일을 한 곳에 둔 내보내기: 하위 페이지·행 페이지를 폴더 대신 링크와 값으로 찾는다
        self.flat = bool(self.ids) and all("/" not in k for k in self.entries)

    def _ctx(self, path: str, depth: int) -> ParseCtx:
        d = _dir_of(path)
        child_dirs = _child_dirs(path)

        def image(src: str) -> str | None:
            p = _resolve_rel(d, src)
            if not p or not IMAGE_EXT.search(p) or p not in self.entries:
                return None
            tok = self._image_tokens.get(p)
            if tok is None:
                if len(self.images) >= MAX_IMAGES:
                    return None
                tok = self._image_tokens[p] = f"{IMAGE_TOKEN}{len(self.images)}"
                self.images.append((tok, p, self.entries[p].data))
            return tok

        def page_link(href: str) -> dict | None:
            p = _resolve_rel(d, href)
            if (not p or p not in self.ids or p in self.consumed or not (self.flat or p.startswith(child_dirs))
                    or depth + 1 > MAX_PAGE_DEPTH):
                return None
            full = re.sub(r"\.csv$", "_all.csv", p, flags=re.IGNORECASE)
            if full != p and full in self.ids and full not in self.consumed:
                self.consumed.add(p)  # 데이터베이스 링크는 보기 하나(.csv) 대신 전체 행(_all.csv)으로
                p = full
            spec = self.page(p, depth + 1)
            if spec["type"] == "collection_view_page":
                # 내보내기는 인라인·하위 페이지 데이터베이스를 똑같이 링크로 쓴다: 링크 자리에서는 페이지 안 표로
                spec["type"] = "collection_view"
            return spec

        def link(href: str) -> str | None:
            p = _resolve_rel(d, href)
            if p and p in self.ids:
                return "/" + _compact(self.ids[p])
            return None

        return ParseCtx(resolve_image=image, resolve_link=link, resolve_page_link=page_link, budget=self.budget)

    def page(self, path: str, depth: int = 0) -> dict:
        self.consumed.add(path)
        child_dirs = _child_dirs(path)
        ctx = self._ctx(path, depth)
        text = decode_text(self.entries[path].data)
        spec = page_from_text(path, text, ctx)
        spec["id"] = self.ids[path]
        if spec["type"] == "collection_view_page":
            # 내보내기의 행 페이지("<DB>/<행 제목> <id>.md")는 행 본문이 된다
            row_pages: dict[str, list[str]] = defaultdict(list)
            pool = self.by_dir.get("", []) if self.flat else [k for c in child_dirs for k in self.by_dir.get(c, [])]
            for k in pool:
                if _ROW_PAGE.search(k) and k not in self.consumed:
                    row_pages[_row_key(title_from_file_name(k))].append(k)
            def row_body(k: str) -> list[dict]:
                self.consumed.add(k)
                row_spec = page_from_text(k, decode_text(self.entries[k].data), self._ctx(k, depth + 1))
                kids = []
                for c in row_spec.get("children") or []:
                    plain = "".join(x[0] for x in c.get("text") or []) if isinstance(c.get("text"), list) else ""
                    if c["type"] == "text" and len(c.get("text") or []) <= 2 and _ROW_PROP_LINE.match(plain):
                        continue  # 행 내보내기 맨 앞의 "속성: 값" 줄
                    kids.append(c)
                return kids

            if depth + 1 <= MAX_PAGE_DEPTH:
                for row in spec["db"]["rows"]:
                    title = str(row["values"].get("title") or "")
                    cands = [k for k in row_pages.get(_row_key(title), []) if k not in self.consumed]
                    # 한 곳에 모인 내보내기는 여러 데이터베이스의 같은 제목 행이 섞여 있어 값이 맞는 것을 고른다
                    match = (max(cands, key=lambda k: self._row_score(k, row, spec["db"]["schema"]), default=None)
                             if self.flat else next(iter(cands), None))
                    if match:
                        self.budget[0] += 1  # 행 페이지 자체는 이미 셌다
                        row["children"] = row_body(match)
                # CSV에 없는 행 페이지(빈 행·템플릿)도 밖으로 흩어지지 않게 그 데이터베이스의 행으로
                # (한 곳에 모인 내보내기는 어느 데이터베이스 것인지 알 수 없어 그대로 둔다)
                for k in [] if self.flat else [k for ks in row_pages.values() for k in ks if k not in self.consumed]:
                    t = title_from_file_name(k)
                    spec["db"]["rows"].append({"values": {"title": t} if _row_key(t) else {}, "children": row_body(k)})
        elif depth + 1 <= MAX_PAGE_DEPTH:
            rest = [k for c in child_dirs for k in self.by_dir.get(c, []) if k not in self.consumed]
            prefer_all = {re.sub(r"_all\.csv$", ".csv", k, flags=re.IGNORECASE) for k in rest if re.search(r"_all\.csv$", k, re.IGNORECASE)}
            for k in rest:
                if k in prefer_all or k in self.consumed:
                    continue
                spec.setdefault("children", []).append(self.page(k, depth + 1))
        return spec

    def _row_score(self, path: str, row: dict, schema: dict) -> int:
        """행 페이지 맨 앞의 "속성: 값" 줄이 CSV 행 값과 맞은 수 - 어긋난 수."""
        props: dict[str, str] = {}
        for line in decode_text(self.entries[path].data).splitlines()[:60]:
            m = re.match(r"^([^:\n]{1,40}): (.*)$", line.strip())
            if m:
                props.setdefault(m.group(1).strip(), m.group(2))
        values = row.get("values") or {}
        return sum((1 if _norm_value(props[col["name"]]) == _norm_value(values.get(pid, "")) else -1)
                   for pid, col in schema.items() if col.get("name") in props)

    def _links(self) -> tuple[set[str], set[str]]:
        """(다른 페이지가 링크하는 파일(데이터베이스 보기 링크면 _all.csv도), 다른 파일을 링크하는 페이지)."""
        linked: set[str] = set()
        linking: set[str] = set()
        for k in self.ids:
            if not _ROW_PAGE.search(k):
                continue
            for href in _LINK_HREF.findall(decode_text(self.entries[k].data)):
                p = _resolve_rel(_dir_of(k), href)
                if p and p in self.ids and p != k:
                    linked.update((p, re.sub(r"\.csv$", "_all.csv", p, flags=re.IGNORECASE)))
                    linking.add(k)
        return linked, linking

    def specs(self) -> list[dict]:
        out: list[dict] = []
        roots = self.by_dir.get("", [])
        if self.flat:
            # 아무도 링크하지 않고 다른 것을 링크하는 페이지(맨 위 페이지)부터: 링크된 페이지·데이터베이스와 그 행
            # 페이지가 먼저 그 아래로 들어가야, 링크 없는 행 페이지가 맨 위로 흩어지지 않는다
            linked, linking = self._links()
            roots = sorted(roots, key=lambda k: (k in linked, k not in linking))
        prefer_all = {re.sub(r"_all\.csv$", ".csv", k, flags=re.IGNORECASE) for k in roots if re.search(r"_all\.csv$", k, re.IGNORECASE)}
        for k in roots:
            if k not in self.consumed and k not in prefer_all:
                out.append(self.page(k))
        # 페이지 파일이 없는 폴더(또는 너무 깊은 페이지) → 맨 위 폴더마다 페이지 하나
        by_top: dict[str, list[str]] = defaultdict(list)
        for k in sorted(self.ids):
            if k not in self.consumed and "/" in k:
                by_top[k.split("/")[0]].append(k)
        for folder, files in by_top.items():
            self.budget[0] -= 1
            children = [self.page(f) for f in files if f not in self.consumed]
            out.append({"type": "page", "text": title_from_file_name(folder), "children": children})
        return out


def zip_specs(data: bytes, budget: list[int], zb: ZipBudget | None = None) -> tuple[list[dict], list[tuple[str, str, bytes]]]:
    """ZIP 바이트 → (명세들, 저장할 그림들). 풀 수 없으면 ZipError, 페이지가 없으면 ZipError.

    `zb`는 한 요청의 ZIP들이 함께 쓰는 풀기 예산(여러 ZIP을 올려 상한을 곱하지 못하게)."""
    zb = zb or ZipBudget()
    entries = read_zip(data, zb)
    inner = [e for e in entries if e.name.lower().endswith(".zip")]
    # 내보내기는 "내보내기-….zip"(예전 이름 "Export-….zip")을 한 겹 더 싼다: 한 단계만 푼다
    if inner and all(e.name.lower().endswith(".zip") or not PAGE_EXT.search(e.name) for e in entries):
        entries = [x for e in inner for x in read_zip(e.data, zb)]
    tops = {e.name.split("/")[0] for e in entries}
    if len(tops) == 1 and all("/" in e.name for e in entries):
        cut = len(next(iter(tops))) + 1
        entries = [ZipEntry(e.name[cut:], e.data) for e in entries]
    z = ZipImport(entries, budget)
    specs = z.specs()
    if not specs:
        raise ZipError("ZIP 안에 가져올 Markdown, HTML, CSV 파일이 없습니다.")
    return specs, z.images


def replace_image_urls(specs: list[dict], urls: dict[str, str]) -> None:
    """`zip-image:` 표를 저장한 파일 주소로. 저장하지 못한 그림 블록은 뺀다."""
    stack = [specs]
    while stack:
        lst = stack.pop()
        keep = []
        for s in lst:
            url = s.get("url")
            if isinstance(url, str) and url.startswith(IMAGE_TOKEN):
                if url not in urls:
                    continue
                s["url"] = urls[url]
            keep.append(s)
            if s.get("children"):
                stack.append(s["children"])
            for row in (s.get("db") or {}).get("rows") or []:
                if row.get("children"):
                    stack.append(row["children"])
        lst[:] = keep


def count_pages(specs: list[dict]) -> tuple[int, int]:
    """(페이지 수, 데이터베이스 수)."""
    pages = dbs = 0
    stack = list(specs)
    while stack:
        s = stack.pop()
        if s.get("type") == "page":
            pages += 1
        if s.get("type") in ("collection_view_page", "collection_view"):
            dbs += 1
            for r in (s.get("db") or {}).get("rows") or []:
                stack.extend(r.get("children") or [])
        stack.extend(s.get("children") or [])
    return pages, dbs
