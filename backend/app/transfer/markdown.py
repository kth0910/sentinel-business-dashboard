"""Markdown → 블록 명세: 원본 content/markdown.ts.

ATX·setext 제목, 중첩 글머리·번호·할 일 목록, 인용, 내보내기의 `<aside>` 콜아웃과 `<details>` 토글, 코드 펜스(언어
이름 맞추기), `$$` 수식, 구분선, 파이프 표, 이미지, 인라인 굵게·기울임·취소선·밑줄·코드·링크·`$수식$`.

원본과 다른 점(서버 하나가 멈추지 않게): 닫는 기호·괄호 짝을 한 번에 미리 찾아 두어 입력 길이에 거의 비례하는 시간에
끝난다(원본은 여는 기호마다 끝까지 훑어 최악에 제곱). 중첩은 `MAX_DEPTH`단계까지, 아주 긴 줄·글자는 서식 없이 둔다.
"""
import bisect
import json
import re

from app.transfer.parsectx import MAX_DEPTH, MAX_INLINE, MAX_LINE, ParseCtx

# ---------------------------------------------------------------- inline

_ESCAPABLE = set("\\`*_{}[]()#+-.!~$<>|")
_TITLE_IN_HREF = re.compile(r"^(\S+)\s+[\"'(].*[\"')]$")
_AUTOLINK = re.compile(r"<(https?://[^\s>]+)>")
_BR = re.compile(r"<br\s*/?>", re.IGNORECASE)
_U_OPEN = re.compile(r"<u>", re.IGNORECASE)
_MARK_OPEN = re.compile(r"<mark[^>\n]{0,200}>", re.IGNORECASE)
_URL_TRAIL = ".,;:!?)]"


def _push(out: list, text: str, anns: list) -> None:
    # 합치기는 `_merge`가 끝에 한 번(여기서 `+=`로 합치면 잘게 나뉜 긴 줄에서 제곱 시간)
    if text:
        out.append([text, [list(a) for a in anns]] if anns else [text])


def _merge(out: list) -> list:
    """꾸밈이 같은 이웃 조각을 하나로(멘션·수식 조각은 그대로)."""
    merged: list = []
    parts: list[str] = []
    for d in out:
        special = "‣" in d[0] or "⁍" in d[0]
        if merged and not special and parts:
            last = merged[-1]
            if (last[1] if len(last) > 1 else []) == (d[1] if len(d) > 1 else []):
                parts.append(d[0])
                continue
        if parts:
            merged[-1][0] = "".join(parts)
        merged.append(d)
        parts = [] if special else [d[0]]
    if parts:
        merged[-1][0] = "".join(parts)
    return merged


class _Finder:
    """같은 문자열에서 위치가 커지기만 하는 `find` 질의를 한 번 훑기로(찾지 못한 결과를 기억)."""

    def __init__(self, s: str, sub: str, *, lower: bool = False):
        self.s = s.lower() if lower else s
        self.sub = sub
        self.last = -2  # 마지막 결과(-1: 더 없음)

    def find(self, pos: int) -> int:
        if self.last == -1:
            return -1
        if self.last >= pos:
            return self.last
        self.last = self.s.find(self.sub, pos)
        return self.last


def _escaped(s: str, j: int) -> bool:
    n = 0
    while j - 1 - n >= 0 and s[j - 1 - n] == "\\":
        n += 1
    return n % 2 == 1


class _Inline:
    def __init__(self, s: str, ctx: ParseCtx):
        self.s = s
        self.ctx = ctx
        n = len(s)
        # 대괄호·소괄호 짝(한 번 훑기)
        self.bracket: dict[int, int] = {}
        self.paren: dict[int, int] = {}
        bstack: list[int] = []
        pstack: list[int] = []
        i = 0
        while i < n:
            c = s[i]
            if c == "\\":
                i += 2
                continue
            if c == "[":
                bstack.append(i)
            elif c == "]" and bstack:
                self.bracket[bstack.pop()] = i
            elif c == "(":
                pstack.append(i)
            elif c == ")" and pstack:
                self.paren[pstack.pop()] = i
            i += 1
        # 기울임을 닫을 수 있는 자리(원본 조건: 같은 기호가 이어지지 않고, 앞이 공백·같은 기호가 아님)
        self.italic: dict[str, list[int]] = {"*": [], "_": []}
        for j, c in enumerate(s):
            if c in "*_" and not _escaped(s, j):
                nxt = s[j + 1] if j + 1 < n else ""
                prev = s[j - 1] if j > 0 else ""
                if nxt != c and prev not in (" ", c) and not (c == "_" and nxt.isalnum()):
                    self.italic[c].append(j)
        self.finders: dict[str, _Finder] = {}

    def _find(self, sub: str, pos: int, *, skip_escaped: bool = False, lower: bool = False) -> int:
        key = ("l:" if lower else "") + sub
        f = self.finders.get(key)
        if f is None:
            f = self.finders[key] = _Finder(self.s, sub, lower=lower)
        j = f.find(pos)
        while skip_escaped and j >= 0 and _escaped(self.s, j):
            f.last = -2
            j = f.find(j + 1)
        return j


def parse_inline(src: str, ctx: ParseCtx, anns: list | None = None) -> list:
    """인라인 Markdown → 리치 텍스트."""
    anns = anns or []
    if len(src) > MAX_INLINE:
        return [[src, anns]] if anns else ([[src]] if src else [])
    return _parse(_Inline(src, ctx), 0, len(src), anns)


def _sub(p: "_Inline", a: int, b: int, anns: list) -> list:
    # 안쪽 조각은 그 조각만의 짝 표로 다시 본다(같은 종류 서식은 한 번만 들어가므로 깊이는 몇 단계뿐)
    return _parse(_Inline(p.s[a:b], p.ctx), 0, b - a, anns)


def _parse(p: _Inline, start: int, end: int, anns: list) -> list:
    s = p.s
    out: list = []
    buf: list[str] = []
    kinds = {a[0] for a in anns}

    def flush() -> None:
        if buf:
            _push(out, "".join(buf), anns)
            buf.clear()

    def emit(inner: list) -> None:
        flush()
        for d in inner:
            if "‣" in d[0] or "⁍" in d[0]:
                out.append(d)
            else:
                _push(out, d[0], d[1] if len(d) > 1 else [])

    i = start
    while i < end:
        ch = s[i]
        nxt = s[i + 1] if i + 1 < end else ""
        if ch == "\\" and nxt in _ESCAPABLE and nxt:
            buf.append(nxt)
            i += 2
            continue
        if ch == "`":
            n = 1
            while i + n < end and s[i + n] == "`":
                n += 1
            close = p._find("`" * n, i + n)
            if 0 < close and close + n <= end:
                code = s[i + n:close]
                if code.startswith(" ") and code.endswith(" ") and code.strip():
                    code = code[1:-1]
                flush()
                _push(out, code, [*anns, ["c"]])
                i = close + n
                continue
            buf.append("`" * n)
            i += n
            continue
        if ch == "$" and nxt not in ("$", " ", ""):
            close = p._find("$", i + 1)
            if i + 1 < close < end and s[close - 1] != " " and not (close + 1 < end and s[close + 1].isdigit()):
                flush()
                out.append(["⁍", [*[list(a) for a in anns], ["e", s[i + 1:close]]]])
                i = close + 1
                continue
        if (ch == "[" or (ch == "!" and nxt == "[")) and "a" not in kinds:
            open_ = i + 1 if ch == "!" else i
            close = p.bracket.get(open_, -1)
            if 0 < close < end - 1 and s[close + 1] == "(":
                pend = p.paren.get(close + 1, -1)
                if 0 < pend < end:
                    text = s[open_ + 1:close]
                    href = s[close + 2:pend].strip()
                    m = _TITLE_IN_HREF.match(href)
                    if m:
                        href = m.group(1)
                    if href.startswith("<") and href.endswith(">"):
                        href = href[1:-1]
                    resolved = p.ctx.link(href)
                    label_a, label_b = (open_ + 1, close) if text else (close + 2, pend)
                    emit(_sub(p, label_a, label_b, [*anns, ["a", resolved]] if resolved else anns))
                    i = pend + 1
                    continue
        if ch == "<":
            m = _AUTOLINK.match(s, i, end)
            if m:
                flush()
                href = p.ctx.link(m.group(1))
                _push(out, m.group(1), [*anns, ["a", href]] if href and "a" not in kinds else anns)
                i = m.end()
                continue
            m = _BR.match(s, i, end)
            if m:
                buf.append("\n")
                i = m.end()
                continue
            m = _U_OPEN.match(s, i, end)
            if m and "_" not in kinds:
                close = p._find("</u>", m.end(), lower=True)
                if 0 <= close and close + 4 <= end:
                    emit(_sub(p, m.end(), close, [*anns, ["_"]]))
                    i = close + 4
                    continue
            m = _MARK_OPEN.match(s, i, end)
            if m and "h" not in kinds:
                close = p._find("</mark>", m.end(), lower=True)
                if 0 <= close and close + 7 <= end:
                    emit(_sub(p, m.end(), close, [*anns, ["h", "yellow_background"]]))
                    i = close + 7
                    continue
        if (s.startswith("**", i) or s.startswith("__", i)) and i + 2 <= end and "b" not in kinds:
            delim = s[i:i + 2]
            close = p._find(delim, i + 2, skip_escaped=True)
            if 0 < close and close + 2 < end and s[close + 2] == delim[0]:
                close += 1  # `***`로 끝나면 안쪽 기울임이 먼저 닫힌다(**굵게 *기울임***)
            if i + 2 < close and close + 2 <= end and s[i + 2] != " ":
                emit(_sub(p, i + 2, close, [*anns, ["b"]]))
                i = close + 2
                continue
        if s.startswith("~~", i) and "s" not in kinds:
            close = p._find("~~", i + 2, skip_escaped=True)
            if i + 2 < close and close + 2 <= end:
                emit(_sub(p, i + 2, close, [*anns, ["s"]]))
                i = close + 2
                continue
        if ch in "*_" and "i" not in kinds and nxt not in (ch, " ", ""):
            word_before = i > start and s[i - 1].isalnum()
            if not (ch == "_" and word_before):
                cands = p.italic[ch]
                k = bisect.bisect_right(cands, i + 1)
                close = cands[k] if k < len(cands) else -1
                if i + 1 < close < end:
                    emit(_sub(p, i + 1, close, [*anns, ["i"]]))
                    i = close + 1
                    continue
        if (s.startswith("http://", i) or s.startswith("https://", i)) and "a" not in kinds and (i == start or s[i - 1] in " \t\n("):
            j = i
            while j < end and not s[j].isspace():
                j += 1
            url = s[i:j].rstrip(_URL_TRAIL)
            if url:
                flush()
                _push(out, url, [*anns, ["a", url]])
                i += len(url)
                continue
        buf.append(ch)
        i += 1
    flush()
    return _merge(out)


# ---------------------------------------------------------------- blocks

_LANG = {
    "js": "JavaScript", "javascript": "JavaScript", "jsx": "JavaScript", "mjs": "JavaScript", "ts": "TypeScript",
    "tsx": "TypeScript", "typescript": "TypeScript", "py": "Python", "python": "Python", "rb": "Ruby", "ruby": "Ruby",
    "sh": "Shell", "shell": "Shell", "bash": "Bash", "zsh": "Shell", "console": "Shell", "ps1": "PowerShell",
    "powershell": "PowerShell", "yml": "YAML", "yaml": "YAML", "json": "JSON", "html": "HTML", "xml": "XML", "css": "CSS",
    "scss": "SCSS", "sass": "Sass", "less": "Less", "md": "Markdown", "markdown": "Markdown", "sql": "SQL", "go": "Go",
    "golang": "Go", "rs": "Rust", "rust": "Rust", "java": "Java", "kt": "Kotlin", "kotlin": "Kotlin", "swift": "Swift",
    "c": "C", "h": "C", "cpp": "C++", "c++": "C++", "cc": "C++", "cs": "C#", "csharp": "C#", "php": "PHP", "r": "R",
    "scala": "Scala", "dart": "Dart", "lua": "Lua", "perl": "Perl", "pl": "Perl", "hs": "Haskell", "haskell": "Haskell",
    "toml": "TOML", "dockerfile": "Docker", "docker": "Docker", "makefile": "Makefile", "make": "Makefile",
    "graphql": "GraphQL", "gql": "GraphQL", "diff": "Diff", "patch": "Diff", "tex": "LaTeX", "latex": "LaTeX",
    "mermaid": "Mermaid", "text": "Plain Text", "txt": "Plain Text", "plaintext": "Plain Text", "plain": "Plain Text",
}


def code_language(info: str) -> str:
    parts = info.strip().split()
    k = parts[0].lower()[:40] if parts else ""
    if not k:
        return "Plain Text"
    return _LANG.get(k, k[:1].upper() + k[1:])


class _Line:
    __slots__ = ("indent", "text", "raw")

    def __init__(self, indent: int, text: str, raw: str):
        self.indent, self.text, self.raw = indent, text, raw


def _to_lines(src: str) -> list[_Line]:
    out = []
    for raw in src.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        expanded = raw.replace("\t", "    ")
        stripped = expanded.lstrip(" ")
        out.append(_Line(len(expanded) - len(stripped), stripped, expanded))
    return out


_FENCE = re.compile(r"^(`{3,}|~{3,})([^`]*)$")
_HEADING = re.compile(r"^(#{1,6})(?:[ \t]+(.*))?$")
_HR = re.compile(r"^(?:(?:-[ \t]*){3,}|(?:\*[ \t]*){3,}|(?:_[ \t]*){3,})$")
_BULLET = re.compile(r"^([-*+])\s+(.*)$")
_ORDERED = re.compile(r"^(\d{1,9})[.)]\s+(.*)$")
_TASK = re.compile(r"^\[([ xX])\]\s+(.*)$")
_IMAGE_LINE = re.compile(r"^!\[([^\]\n]{0,1000})\]\(([^)\s]+)(?:\s+[\"'][^\"'\n]{0,1000}[\"'])?\)\s*$")
_SEP_CELL = re.compile(r":?-{2,}:?")
_ASIDE = re.compile(r"^<aside\b[^>]{0,200}>", re.IGNORECASE)
_ASIDE_END = re.compile(r"</aside>\s*$", re.IGNORECASE)
_DETAILS = re.compile(r"^<details\b[^>]{0,200}>", re.IGNORECASE)
_DETAILS_END = re.compile(r"</details>\s*$", re.IGNORECASE)
_SETEXT_EQ = re.compile(r"^=+\s*$")
_SETEXT_DASH = re.compile(r"^-{2,}\s*$")
_ONLY_LINK = re.compile(r"^\[([^\]\n]{1,1000})\]\(((?:[^()\n]|\([^()\n]{0,500}\)){1,2000})\)$")  # 주소 안 괄호 한 겹: "제목(완료).md"
_FRONT_TITLE = re.compile(r"^title:(.*)$", re.MULTILINE)


def _table_sep(t: str) -> bool:
    """`| --- | :--: |` 구분 줄(정규식 대신 칸마다 본다: 공백이 긴 줄에서 되돌아가며 느려지지 않게)."""
    s = t.strip()
    if not s or len(s) > MAX_LINE or "-" not in s:
        return False
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return all(_SEP_CELL.fullmatch(c.strip()) for c in s.split("|"))


def _heading(t: str) -> tuple[int, str] | None:
    """ATX 제목 → (단계, 글). 끝의 `#` 줄은 앞에 공백이 있을 때만 뗀다."""
    m = _HEADING.match(t)
    if not m:
        return None
    body = (m.group(2) or "").rstrip(" \t")
    stripped = body.rstrip("#")
    if stripped != body and (not stripped or stripped[-1] in " \t"):
        body = stripped.rstrip(" \t")
    return len(m.group(1)), body


def _summary(rest: str) -> tuple[str, str] | None:
    """`<summary>글</summary>나머지` → (글, 나머지)."""
    low = rest.lower()
    a = low.find("<summary>")
    if a < 0:
        return None
    b = low.find("</summary>", a + 9)
    if b < 0:
        return None
    return rest[a + 9:b], rest[b + 10:]


def _is_block_start(t: str) -> bool:
    if len(t) > MAX_LINE:
        return False
    return bool(
        _FENCE.match(t) or _HEADING.match(t) or _HR.match(t) or _BULLET.match(t) or _ORDERED.match(t)
        or t.startswith(">") or t.startswith("$$") or _ASIDE.match(t) or _DETAILS.match(t) or _IMAGE_LINE.match(t)
    )


def _split_row(t: str) -> list[str]:
    s = t.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    cells, cur, i = [], [], 0
    while i < len(s):
        if s[i] == "\\" and i + 1 < len(s) and s[i + 1] == "|":
            cur.append("|")
            i += 2
            continue
        if s[i] == "|":
            cells.append("".join(cur).strip())
            cur = []
        else:
            cur.append(s[i])
        i += 1
    cells.append("".join(cur).strip())
    return cells[:100]


def _is_emoji_start(s: str) -> int:
    """글 앞의 이모지(대략) 길이. 없으면 0."""
    if not s:
        return 0
    c = ord(s[0])
    if not (0x2190 <= c <= 0x2BFF or 0x1F000 <= c <= 0x1FAFF or c in (0x00A9, 0x00AE)):
        return 0
    n = 1
    while n < len(s) and (s[n] in "️‍" or 0x1F3FB <= ord(s[n]) <= 0x1F3FF or (s[n - 1] == "‍")):
        n += 1
    return n


def _plain_block(lines: list[_Line], ctx: ParseCtx) -> list[dict]:
    """깊이 상한을 넘은 내용: 구조를 더 보지 않고 글자 문단 하나로."""
    text = "\n".join(line.text for line in lines if line.text.strip())
    if not text:
        return []
    ctx.spend()
    return [{"type": "text", "text": [[text[:MAX_INLINE]]]}]


def _parse_lines(lines: list[_Line], ctx: ParseCtx, depth: int) -> list[dict]:
    if depth > MAX_DEPTH:
        return _plain_block(lines, ctx)
    non_blank = [ln.indent for ln in lines if ln.text.strip()]
    base = min(non_blank) if non_blank else 0
    L = [_Line(ln.indent - base, ln.text, ln.raw) if ln.text.strip() else _Line(0, "", "") for ln in lines]
    n = len(L)
    # 다음 빈 줄 아닌 줄의 번호(빈 줄마다 앞을 내다보는 일을 한 번으로)
    next_non_blank = [n] * (n + 1)
    for k in range(n - 1, -1, -1):
        next_non_blank[k] = k if L[k].text.strip() else next_non_blank[k + 1]
    out: list[dict] = []

    def text(s: str) -> list:
        return parse_inline(s, ctx)

    def push(spec: dict) -> None:
        ctx.spend()
        out.append(spec)

    i = 0
    while i < n:
        line = L[i]
        t = line.text
        if not t.strip():
            i += 1
            continue
        if len(t) > MAX_LINE:
            push({"type": "text", "text": text(t)})
            i += 1
            continue
        fence = _FENCE.match(t)
        if fence:
            marker = fence.group(1)
            body: list[str] = []
            i += 1

            def is_close(lt: str) -> bool:
                tt = lt.strip()
                return len(tt) >= len(marker) and tt == marker[0] * len(tt)

            while i < n and not is_close(L[i].text):
                raw = L[i].raw
                cut = min(line.indent + base, len(raw) - len(raw.lstrip(" ")))
                body.append(raw[cut:])
                i += 1
            i += 1
            push({"type": "code", "text": "\n".join(body), "language": code_language((fence.group(2) or "").strip())})
            continue
        if t.startswith("$$"):
            rest = t[2:]
            if rest.strip().endswith("$$") and len(rest.strip()) > 2:
                push({"type": "equation", "text": rest.strip()[:-2].strip()})
                i += 1
                continue
            body = [rest] if rest.strip() else []
            i += 1
            while i < n and not L[i].text.strip().endswith("$$"):
                body.append(L[i].text)
                i += 1
            if i < n:
                last = L[i].text.strip()[:-2]
                if last:
                    body.append(last)
                i += 1
            push({"type": "equation", "text": "\n".join(body).strip()})
            continue
        m = _ASIDE.match(t)
        if m:
            inner_lines: list[_Line] = []
            first = t[m.end():]
            closed = bool(_ASIDE_END.search(first))
            if closed:
                first = _ASIDE_END.sub("", first)
            if first.strip():
                inner_lines.append(_Line(0, first.strip(), first.strip()))
            i += 1
            while not closed and i < n:
                if _ASIDE_END.search(L[i].text):
                    before = _ASIDE_END.sub("", L[i].text)
                    if before.strip():
                        inner_lines.append(_Line(L[i].indent, before, L[i].raw))
                    i += 1
                    break
                inner_lines.append(L[i])
                i += 1
            inner = _parse_lines(inner_lines, ctx, depth + 1)
            icon = "💡"
            head: list = []
            if inner and inner[0]["type"] == "text":
                first_spec = inner.pop(0)
                ctx.budget[0] += 1
                rtx = [list(d) for d in first_spec.get("text") or []]
                if rtx:
                    k = _is_emoji_start(rtx[0][0])
                    if k:
                        icon = rtx[0][0][:k]
                        rtx[0][0] = rtx[0][0][k:].lstrip(" ")
                head = [d for d in rtx if d[0]]
            push({"type": "callout", "text": head, "icon": icon, "format": {"block_color": "gray_background"},
                  "children": inner})
            continue
        m = _DETAILS.match(t)
        if m:
            rest = t[m.end():]
            summary = ""
            body_lines: list[_Line] = []
            sm = _summary(rest)
            if sm:
                summary, rest = sm
            open_count = 1
            if rest.strip():
                body_lines.append(_Line(0, rest.strip(), rest.strip()))
            i += 1
            while i < n:
                lt = L[i].text
                if not summary and lt.strip().lower().startswith("<summary>"):
                    m2 = _summary(lt.strip())
                    if m2:
                        summary, after = m2
                        if after.strip():
                            body_lines.append(_Line(0, after.strip(), after.strip()))
                        i += 1
                        continue
                if _DETAILS.match(lt):
                    open_count += 1
                if _DETAILS_END.search(lt):
                    open_count -= 1
                    if open_count == 0:
                        before = _DETAILS_END.sub("", lt)
                        if before.strip():
                            body_lines.append(_Line(L[i].indent, before, L[i].raw))
                        i += 1
                        break
                body_lines.append(L[i])
                i += 1
            push({"type": "toggle", "text": text(summary.strip()), "children": _parse_lines(body_lines, ctx, depth + 1)})
            continue
        h = _heading(t)
        if h and line.indent < 4:
            level = h[0]
            kind = "header" if level == 1 else "sub_header" if level == 2 else "sub_sub_header" if level == 3 else "header_4"
            push({"type": kind, "text": text(h[1])})
            i += 1
            continue
        if _HR.match(t.strip()) and line.indent < 4:
            push({"type": "divider"})
            i += 1
            continue
        if t.startswith(">"):
            body_raw: list[str] = []
            while i < n and L[i].text.startswith(">"):
                body_raw.append(re.sub(r"^>\s?", "", L[i].text))
                i += 1
            inner = _parse_lines(_to_lines("\n".join(body_raw)), ctx, depth + 1)
            first_spec = None
            if inner and inner[0]["type"] == "text":
                first_spec = inner.pop(0)
                ctx.budget[0] += 1
            push({"type": "quote", "text": first_spec["text"] if first_spec else [], "children": inner})
            continue
        if "|" in t and i + 1 < n and _table_sep(L[i + 1].text):
            header = _split_row(t)
            rows = [[text(c) for c in header]]
            i += 2
            while i < n and L[i].text.strip() and "|" in L[i].text and len(rows) < 1000:
                cells = _split_row(L[i].text)
                rows.append([text(cells[ci] if ci < len(cells) else "") for ci in range(len(header))])
                i += 1
            ctx.spend(len(rows))
            push({"type": "table", "table": rows, "table_header": True})
            continue
        bullet = _BULLET.match(t)
        ordered = None if bullet else _ORDERED.match(t)
        if bullet or ordered:
            item_text = (bullet or ordered).group(2) or ""
            item_indent = line.indent
            child_lines: list[_Line] = []
            i += 1
            text_lines = [item_text]
            while (i < n and L[i].text.strip() and L[i].indent <= item_indent and not _is_block_start(L[i].text)
                   and "|" not in L[i].text):
                text_lines.append(L[i].text)
                i += 1
            while i < n:
                nl = L[i]
                if not nl.text.strip():
                    j = next_non_blank[i]
                    if j < n and L[j].indent > item_indent:
                        child_lines.extend(L[i:j])
                        i = j
                        continue
                    break
                if nl.indent > item_indent:
                    child_lines.append(nl)
                    i += 1
                    continue
                break
            task = _TASK.match(item_text) if bullet else None
            if task:
                text_lines[0] = task.group(2)
                spec = {"type": "to_do", "checked": task.group(1).lower() == "x", "text": text("\n".join(text_lines))}
            else:
                spec = {"type": "numbered_list" if ordered else "bulleted_list", "text": text("\n".join(text_lines))}
            kids = _parse_lines(child_lines, ctx, depth + 1)
            if kids:
                spec["children"] = kids
            push(spec)
            continue
        img = _IMAGE_LINE.match(t)
        if img:
            src = ctx.image(img.group(2))
            if src:
                spec = {"type": "image", "url": src}
                if img.group(1):
                    spec["props"] = {"caption": [[img.group(1)]]}
                push(spec)
            i += 1
            continue
        para = [t]
        i += 1
        while (i < n and L[i].text.strip() and len(L[i].text) <= MAX_LINE and not _is_block_start(L[i].text)
               and not ("|" in L[i].text and i + 1 < n and _table_sep(L[i + 1].text))):
            if _SETEXT_EQ.match(L[i].text) or re.match(r"^-+\s*$", L[i].text):
                break
            para.append(L[i].text)
            i += 1
        if i < n and para and (_SETEXT_EQ.match(L[i].text) or _SETEXT_DASH.match(L[i].text)):
            push({"type": "header" if L[i].text.strip().startswith("=") else "sub_header", "text": text(" ".join(para))})
            i += 1
            continue
        joined = "\n".join(para)
        only = _ONLY_LINK.match(joined.strip())
        if only and ctx.resolve_page_link:
            page = ctx.resolve_page_link(only.group(2))
            if page:
                out.append(page)  # 하위 페이지 명세는 그쪽 해석에서 이미 셌다
                continue
        push({"type": "text", "text": text(joined)})
    return out


def parse_markdown(src: str, ctx: ParseCtx, *, title_from_h1: bool = True) -> tuple[str | None, list[dict]]:
    """Markdown 문서 → (제목, 블록 명세들). 맨 앞 `# 제목`은 페이지 제목이 된다(내보내기 규칙)."""
    body = src[1:] if src.startswith("﻿") else src
    body = body.replace("\r\n", "\n")
    title = None
    if body.startswith("---\n"):
        end = body.find("\n---\n", 4)
        if 0 < end < 20_000:
            fm = body[: end + 5]
            tm = _FRONT_TITLE.search(fm)
            if tm:
                title = tm.group(1).strip().strip("\"'").strip() or None
            body = body[end + 5:]
    blocks = _parse_lines(_to_lines(body), ctx, 0)
    if title_from_h1 and title is None and blocks and blocks[0]["type"] == "header":
        title = "".join(d[0] for d in blocks[0]["text"])
        blocks.pop(0)
    return title, blocks


def plain_text_blocks(text: str, ctx: ParseCtx) -> list[dict]:
    """일반 텍스트(.txt): 빈 줄로 나뉜 문단, 줄바꿈은 그대로."""
    out = []
    for para in re.split(r"\n{2,}", text.replace("\r\n", "\n").replace("\r", "\n")):
        para = para.rstrip()
        if para.strip():
            ctx.spend()
            out.append({"type": "text", "text": [[para[:MAX_INLINE * 5]]]})
    return out


def _debug_dump(blocks: list[dict]) -> str:  # pragma: no cover - 디버깅용
    return json.dumps(blocks, ensure_ascii=False, indent=1)
