"""HTML → 블록 명세: 원본 content/html.ts.

표준 라이브러리 `html.parser`로 너그럽게 나무를 만들고(문자 참조도 거기서 푼다) 블록·인라인으로 옮긴다. 내보내기 HTML
(page-title 제목, 할 일 목록, 콜아웃, 토글, 단순 표)을 알아본다.

원본과 다른 점: 나무 깊이(`MAX_TREE_DEPTH`)와 요소 수(`MAX_NODES`)에 상한을 둔다. 넘는 깊이의 태그는 나무에 더 넣지
않고 글자만 이어 붙인다(재귀가 파이썬 한도에 닿지 않게). 목록·인용·토글·콜아웃 중첩은 `MAX_DEPTH`단계까지.
"""
import re
from html.parser import HTMLParser

from app.transfer.markdown import code_language
from app.transfer.parsectx import MAX_DEPTH, ImportTooLarge, ParseCtx

MAX_TREE_DEPTH = 200
MAX_NODES = 300_000

VOID = {"br", "img", "hr", "meta", "link", "input", "source", "col", "area", "base", "wbr", "embed", "track"}
SKIP = {"script", "style", "noscript", "template", "svg", "iframe", "nav", "button", "form", "select", "textarea", "math", "object"}
BLOCK = {
    "p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "blockquote", "pre", "hr", "table", "thead", "tbody",
    "tfoot", "tr", "td", "th", "img", "figure", "figcaption", "details", "summary", "aside", "section", "article", "header",
    "footer", "main", "body", "html", "dl", "dt", "dd",
}
_IMPLICIT = {
    "li": ({"li"}, {"ul", "ol"}), "p": ({"p"}, set()), "tr": ({"tr", "td", "th"}, {"table", "thead", "tbody", "tfoot"}),
    "td": ({"td", "th"}, {"table", "thead", "tbody", "tfoot", "tr"}), "th": ({"td", "th"}, {"table", "thead", "tbody", "tfoot", "tr"}),
    "dt": ({"dt", "dd"}, {"dl"}), "dd": ({"dt", "dd"}, {"dl"}),
}
_WS = re.compile(r"[ \t\r\n\f]+")


class El:
    __slots__ = ("tag", "attrs", "children")

    def __init__(self, tag: str, attrs: dict[str, str]):
        self.tag = tag
        self.attrs = attrs
        self.children: list = []


class _Tree(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = El("root", {})
        self.stack = [self.root]
        self.skip_tag = ""
        self.skip_depth = 0
        self.nodes = 0
        self.title_parts: list[str] = []
        self.in_title = False

    def _count(self) -> None:
        self.nodes += 1
        if self.nodes > MAX_NODES:
            raise ImportTooLarge

    def handle_starttag(self, tag: str, attrs: list) -> None:
        self._open(tag, attrs, self_closing=False)

    def handle_startendtag(self, tag: str, attrs: list) -> None:
        self._open(tag, attrs, self_closing=True)

    def _open(self, tag: str, attrs: list, *, self_closing: bool) -> None:
        tag = tag.lower()
        if self.skip_depth:
            if tag == self.skip_tag and not self_closing:
                self.skip_depth += 1
            return
        if tag == "title":
            self.in_title = not self_closing
            return
        if tag in SKIP or tag == "head":
            if tag == "head":
                return  # 머리 안의 title만 쓰고 나머지 meta·link는 VOID라 글자가 없다
            if not self_closing:
                self.skip_tag, self.skip_depth = tag, 1
            return
        if tag in _IMPLICIT:
            close, limit = _IMPLICIT[tag]
            for k in range(len(self.stack) - 1, 0, -1):
                t = self.stack[k].tag
                if t in limit:
                    break
                if t in close:
                    del self.stack[k:]
                    break
                if tag == "p" and t in BLOCK:
                    break
        self._count()
        el = El(tag, {(k or "").lower(): (v or "") for k, v in attrs[:50]})
        self.stack[-1].children.append(el)
        if tag not in VOID and not self_closing and len(self.stack) < MAX_TREE_DEPTH:
            self.stack.append(el)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if self.skip_depth:
            if tag == self.skip_tag:
                self.skip_depth -= 1
            return
        if tag == "title":
            self.in_title = False
            return
        for k in range(len(self.stack) - 1, 0, -1):
            if self.stack[k].tag == tag:
                del self.stack[k:]
                break

    def handle_data(self, data: str) -> None:
        if self.skip_depth:
            return
        if self.in_title:
            self.title_parts.append(data)
            return
        # 이웃 글도 합치지 않고 따로 둔다(주석 등으로 잘게 나뉜 긴 글을 `+=`로 합치면 제곱 시간). 읽는 쪽이 이어 붙인다
        self._count()
        self.stack[-1].children.append(data)


def parse_html_tree(src: str) -> _Tree:
    t = _Tree()
    t.feed(src)
    t.close()
    return t


def _find(el: El, pred) -> El | None:
    stack = [iter(el.children)]
    while stack:
        for c in stack[-1]:
            if isinstance(c, str):
                continue
            if pred(c):
                return c
            stack.append(iter(c.children))
            break
        else:
            stack.pop()
    return None


def _contains(el: El, target: El) -> bool:
    return _find(el, lambda e: e is target) is not None


def _text_of(n) -> str:
    out: list[str] = []
    stack = [n]
    while stack:
        x = stack.pop()
        if isinstance(x, str):
            out.append(x)
        elif x.tag == "br":
            out.append("\n")
        else:
            stack.extend(reversed(x.children))
    return "".join(out)


def _has_class(el: El, c: str) -> bool:
    return c in (el.attrs.get("class") or "").split()


def _is_block(n) -> bool:
    return not isinstance(n, str) and (n.tag in BLOCK or _has_class(n, "callout"))


# ---------------------------------------------------------------- inline

_INLINE_ANN = {"b": ["b"], "strong": ["b"], "i": ["i"], "em": ["i"], "u": ["_"], "ins": ["_"], "s": ["s"], "del": ["s"],
               "strike": ["s"], "code": ["c"], "kbd": ["c"], "mark": ["h", "yellow_background"]}


def _inline(nodes: list, anns: list, out: list, ctx: ParseCtx, pre: bool = False) -> None:
    """`out`에 [글, 꾸밈] 조각을 붙인다. 꾸밈이 같은 이웃 글은 합친다(조각을 모았다가 끝에 한 번 이어 붙인다:
    `+=`를 거듭하면 글이 길 때 제곱 시간이 든다)."""
    start = len(out)
    pieces: list[list[str]] = []  # out[start + k]의 글 조각들

    def put(t: str, cur: list) -> None:
        if len(out) > start and (out[-1][1] if len(out[-1]) > 1 else []) == cur:
            pieces[-1].append(t)
        else:
            out.append(["", [list(a) for a in cur]] if cur else [""])
            pieces.append([t])

    stack: list = [(iter(nodes), anns, pre)]
    while stack:
        it, cur, is_pre = stack[-1]
        n = next(it, None)
        if n is None:
            stack.pop()
            continue
        if isinstance(n, str):
            t = n if is_pre else _WS.sub(" ", n)
            if t:
                put(t, cur)
            continue
        if n.tag == "br":
            put("\n", cur)
            continue
        if n.tag == "img":
            continue
        add: list = []
        if n.tag in _INLINE_ANN:
            add.append(_INLINE_ANN[n.tag])
        elif n.tag == "a":
            href = n.attrs.get("href") or ""
            resolved = ctx.link(href) if href and not href.startswith("#") else None
            if resolved:
                add.append(["a", resolved])
        elif n.tag == "span":
            st = n.attrs.get("style") or ""
            if re.search(r"font-weight:\s*(bold|[6-9]00)", st):
                add.append(["b"])
            if re.search(r"font-style:\s*italic", st):
                add.append(["i"])
            if "line-through" in st:
                add.append(["s"])
            if "underline" in st:
                add.append(["_"])
        kinds = {a[0] for a in cur}
        nxt = [*cur, *[a for a in add if a[0] not in kinds]]
        stack.append((iter(n.children), nxt, is_pre or n.tag == "pre"))
    for k, parts in enumerate(pieces):
        out[start + k][0] = "".join(parts)


def _rich(nodes: list, ctx: ParseCtx) -> list:
    out: list = []
    _inline(nodes, [], out, ctx)
    if out:
        out[0][0] = out[0][0].lstrip()
        out[-1][0] = out[-1][0].rstrip()
    return [d for d in out if d[0]]


# ---------------------------------------------------------------- blocks

def _image(src: str, ctx: ParseCtx, caption: list | None = None) -> dict | None:
    url = ctx.image(src or "")
    if not url:
        return None
    spec: dict = {"type": "image", "url": url}
    if caption:
        spec["props"] = {"caption": caption}
    return spec


def _list_items(lst: El, ordered: bool, ctx: ParseCtx, depth: int) -> list[dict]:
    out = []
    todo_list = _has_class(lst, "to-do-list")
    for c in lst.children:
        if isinstance(c, str) or c.tag != "li":
            continue
        inline_nodes: list = []
        block_nodes: list = []
        checked = None
        for k in c.children:
            if not isinstance(k, str) and k.tag == "input" and (k.attrs.get("type") or "").lower() == "checkbox":
                checked = "checked" in k.attrs
                continue
            if not isinstance(k, str) and _has_class(k, "checkbox"):
                checked = _has_class(k, "checkbox-on")
                continue
            if not isinstance(k, str) and k.tag in ("ul", "ol", "details", "blockquote", "pre", "table", "figure"):
                block_nodes.append(k)
            elif block_nodes and _is_block(k):
                block_nodes.append(k)
            else:
                inline_nodes.append(k)
        if todo_list and checked is None:
            checked = False
        if checked is not None:
            spec = {"type": "to_do", "checked": checked, "text": _rich(inline_nodes, ctx)}
        else:
            spec = {"type": "numbered_list" if ordered else "bulleted_list", "text": _rich(inline_nodes, ctx)}
        kids = _blocks(block_nodes, ctx, depth + 1)
        if kids:
            spec["children"] = kids
        ctx.spend()
        out.append(spec)
    return out


def _blocks(nodes: list, ctx: ParseCtx, depth: int) -> list[dict]:
    if depth > MAX_DEPTH:
        text = _WS.sub(" ", "".join(_text_of(n) for n in nodes)).strip()
        if not text:
            return []
        ctx.spend()
        return [{"type": "text", "text": [[text]]}]
    out: list[dict] = []
    pending: list = []

    def push(spec: dict | None) -> None:
        if spec is not None:
            ctx.spend()
            out.append(spec)

    def flush() -> None:
        rich = _rich(pending, ctx)
        pending.clear()
        if rich:
            push({"type": "text", "text": rich})

    for n in nodes:
        if isinstance(n, str) or not _is_block(n):
            if not isinstance(n, str) and n.tag == "img":
                flush()
                push(_image(n.attrs.get("src") or "", ctx))
                continue
            if (not isinstance(n, str) and n.tag == "a" and ctx.resolve_page_link
                    and all(isinstance(p, str) and not p.strip() for p in pending)):
                ps = ctx.resolve_page_link(n.attrs.get("href") or "")
                if ps:
                    pending.clear()
                    out.append(ps)
                    continue
            pending.append(n)
            continue
        flush()
        tag = n.tag
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            kind = {"h1": "header", "h2": "sub_header", "h3": "sub_sub_header"}.get(tag, "header_4")
            push({"type": kind, "text": _rich(n.children, ctx)})
        elif tag in ("p", "dt", "dd", "figcaption", "summary"):
            if any(not isinstance(k, str) and (k.tag == "img" or _is_block(k)) for k in n.children):
                out.extend(_blocks(n.children, ctx, depth + 1))
            else:
                push({"type": "text", "text": _rich(n.children, ctx)})
        elif tag in ("ul", "ol"):
            out.extend(_list_items(n, tag == "ol", ctx, depth))
        elif tag == "li":
            push({"type": "bulleted_list", "text": _rich([k for k in n.children if not _is_block(k)], ctx),
                  "children": _blocks([k for k in n.children if _is_block(k)], ctx, depth + 1)})
        elif tag == "blockquote":
            inner = _blocks(n.children, ctx, depth + 1)
            first = inner.pop(0) if inner and inner[0]["type"] == "text" else None
            if first:
                ctx.budget[0] += 1
            push({"type": "quote", "text": first["text"] if first else _rich([k for k in n.children if not _is_block(k)], ctx),
                  "children": inner})
        elif tag == "pre":
            code = _find(n, lambda e: e.tag == "code")
            m = re.search(r"language-([\w+#-]+)", (code.attrs.get("class") if code else None) or n.attrs.get("class") or "")
            text = _text_of(code or n)
            push({"type": "code", "text": text[:-1] if text.endswith("\n") else text, "language": code_language(m.group(1) if m else "")})
        elif tag == "hr":
            push({"type": "divider"})
        elif tag == "img":
            push(_image(n.attrs.get("src") or "", ctx))
        elif tag == "figure":
            if _has_class(n, "callout"):
                push(_callout(n, ctx, depth))
            else:
                img = _find(n, lambda e: e.tag == "img")
                cap = _find(n, lambda e: e.tag == "figcaption")
                if img:
                    push(_image(img.attrs.get("src") or "", ctx, _rich(cap.children, ctx) if cap else None))
                else:
                    out.extend(_blocks(n.children, ctx, depth + 1))
        elif tag == "aside":
            push(_callout(n, ctx, depth))
        elif tag == "details":
            summary = next((k for k in n.children if not isinstance(k, str) and k.tag == "summary"), None)
            push({"type": "toggle", "text": _rich(summary.children, ctx) if summary else [],
                  "children": _blocks([k for k in n.children if k is not summary], ctx, depth + 1)})
        elif tag == "table":
            rows: list = []
            header = False
            stack = [iter(n.children)]
            while stack and len(rows) < 1000:
                k = next(stack[-1], None)
                if k is None:
                    stack.pop()
                    continue
                if isinstance(k, str):
                    continue
                if k.tag == "tr":
                    cells = [c for c in k.children if not isinstance(c, str) and c.tag in ("td", "th")][:100]
                    if not rows and any(c.tag == "th" for c in cells):
                        header = True
                    rows.append([_rich(c.children, ctx) for c in cells])
                elif k.tag != "table":  # 안쪽 표는 따로 보지 않는다
                    stack.append(iter(k.children))
            if rows:
                width = max(len(r) for r in rows)
                rows = [r + [[] for _ in range(width - len(r))] for r in rows]
                ctx.spend(len(rows))
                push({"type": "table", "table": rows, "table_header": header})
        elif _has_class(n, "callout"):
            push(_callout(n, ctx, depth))
        else:
            out.extend(_blocks(n.children, ctx, depth))  # div·section 같은 감싸개는 단계를 세지 않는다(나무 깊이로 막힘)
    flush()
    return out


def _callout(n: El, ctx: ParseCtx, depth: int) -> dict:
    icon_el = _find(n, lambda e: _has_class(e, "icon"))
    icon = _text_of(icon_el).strip()[:16] if icon_el else ""
    rest = [k for k in n.children if k is not icon_el and not (icon_el and not isinstance(k, str) and _contains(k, icon_el))]
    inner = _blocks(rest if rest else n.children, ctx, depth + 1)
    first = inner.pop(0) if inner and inner[0]["type"] == "text" else None
    if first:
        ctx.budget[0] += 1
    return {"type": "callout", "icon": icon or "💡", "text": first["text"] if first else [],
            "format": {"block_color": "gray_background"}, "children": inner}


def parse_html(src: str, ctx: ParseCtx) -> tuple[str | None, list[dict]]:
    """HTML 문서 → (제목, 블록 명세들)."""
    tree = parse_html_tree(src)
    root = tree.root
    page_title = _find(root, lambda e: _has_class(e, "page-title"))
    body = _find(root, lambda e: _has_class(e, "page-body")) or _find(root, lambda e: e.tag == "body") or root
    title = _text_of(page_title).strip() if page_title else _WS.sub(" ", "".join(tree.title_parts)).strip()
    kids = [k for k in body.children
            if not (not isinstance(k, str) and page_title is not None
                    and (k is page_title or (k.tag == "header" and _contains(k, page_title))))]
    blocks = _blocks(kids, ctx, 0)
    if not title and blocks and blocks[0]["type"] == "header":
        title = "".join(d[0] for d in blocks[0]["text"])
        blocks = blocks[1:]
    return (title or None), blocks
