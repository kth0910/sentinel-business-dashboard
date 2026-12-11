// Clipboard for the editor: copy/cut/paste of rich HTML + internal block JSON + Markdown (plain text).
// - text selection inside one leaf → partial rich text (keeps marks, links, mentions, equations)
// - block selection → block trees (nested lists, to-dos, code, quotes, toggles …)
// - paste: internal JSON > HTML > Markdown/plain; images/files upload into image/file blocks; a bare URL pastes as a
// link and opens the "Paste as" menu; a URL over a selection links it (ed-paste-url-on-selection).
import type { BlockRecord, BlockType } from '@nc/shared/records.ts';
import {
  annotationsAt, annotationsOf, deleteRange, insertRich, insertText, length, slice, toPlainText, EQUATION_CHAR, MENTION_CHAR,
  type Annotation, type DateValue, type RichText,
} from '@nc/shared/richtext.ts';
import { TEXT_BLOCKS, canHaveChildren } from '@nc/shared/blocks.ts';
import { newId } from '@nc/shared/ids.ts';
import { createBlockIn, deleteBlocksIn, getBlock, moveBlocksIn, run, setTitle } from '../../lib/blocks.ts';
import { uploadFile } from '../../lib/api.ts';
import { records } from '../../lib/store/records.ts';
import { useSession } from '../../lib/store/session.ts';
import { useUI } from '../../lib/store/ui.ts';
import { pageUrl } from '../../lib/router.ts';
import type { LeafApi } from './RichTextEditable.tsx';
import { useEditor } from './editorState.ts';
import { titleOf } from './commands.ts';
import { commitText } from './textHandlers.ts';
import { formatDateValue } from './inline/dates.ts';
import { columnId } from './blocks/factories.ts';

export const BLOCKS_MIME = 'application/x-nc-blocks';

export interface ParsedBlock {
  type: BlockType;
  title: RichText;
  props?: Record<string, any>;
  format?: Record<string, any>;
  children?: ParsedBlock[];
  /** data: image to upload once the block exists (never stored in the block itself) */
  upload?: string;
}

// ------------------------------------------------------------------------------------------------
// Markdown → blocks

function inlineMarkdown(s: string): RichText {
 // **bold**, __bold__, *italic*, _italic_, `code`, ~~strike~~, [text](url), $$tex$$, bare URLs.
 // `_` never works inside a word (user_name_field) and a single `~` is not strikethrough (10~20명), as in CommonMark/GFM.
  const out: RichText = [];
  const re = /(\*\*[^*]+\*\*|(?<![\p{L}\p{N}_])__[^_]+__(?![\p{L}\p{N}_])|`[^`]+`|~~[^~]+~~|\$\$[^$]+\$\$|\*[^*\s][^*]*\*|(?<![\p{L}\p{N}_])_[^_\s][^_]*_(?![\p{L}\p{N}_])|\[[^\]]+\]\([^)\s]+\)|https?:\/\/[^\s<>()]+)/gu;
  let last = 0;
  for (const m of s.matchAll(re)) {
    if (m.index! > last) out.push([s.slice(last, m.index)]);
    const tok = m[0];
    if (tok.startsWith('**') || tok.startsWith('__')) out.push([tok.slice(2, -2), [['b']]]);
    else if (tok.startsWith('`')) out.push([tok.slice(1, -1), [['c']]]);
    else if (tok.startsWith('~~')) out.push([tok.slice(2, -2), [['s']]]);
    else if (tok.startsWith('$$')) out.push([EQUATION_CHAR, [['e', tok.slice(2, -2)]]]);
    else if (tok.startsWith('[')) {
      const mm = /^\[([^\]]+)\]\(([^)\s]+)\)$/.exec(tok)!;
      const href = safeHref(mm[2]);
      out.push(href ? [mm[1], [['a', href]]] : [mm[1]]);
    } else if (/^https?:/.test(tok)) out.push([tok, [['a', tok]]]);
    else out.push([tok.slice(1, -1), [['i']]]);
    last = m.index! + tok.length;
  }
  if (last < s.length) out.push([s.slice(last)]);
  return out.filter((d) => d[0]);
}

/** Bare URLs become links; nothing else in plain text is interpreted. */
function linkUrls(s: string): RichText {
  const out: RichText = [];
  let last = 0;
  for (const m of s.matchAll(/https?:\/\/[^\s<>()]+/g)) {
    if (m.index! > last) out.push([s.slice(last, m.index)]);
    out.push([m[0], [['a', m[0]]]]);
    last = m.index! + m[0].length;
  }
  if (last < s.length) out.push([s.slice(last)]);
  return out.filter((d) => d[0]);
}

/** Link targets kept from pasted content: absolute web/mail/phone links only. A relative link has no page to resolve
 * against (the clipboard does not say where it was copied from), and javascript:/data: links are unsafe. */
export function safeHref(href: string | null | undefined): string | null {
  const h = (href ?? '').trim();
  if (h.startsWith('//')) return `https:${h}`;
  return /^(https?:|mailto:|tel:)/i.test(h) ? h : null;
}

/** Image block for a pasted image source: web images stay linked, data: images are uploaded after the paste, and
 * sources nothing else can open (file:///, blob:, relative paths) are dropped. */
function imageBlock(src: string | null | undefined): ParsedBlock | null {
  const s = (src ?? '').trim();
  if (/^data:image\//i.test(s)) return { type: 'image', title: [], upload: s };
  const url = s.startsWith('//') ? `https:${s}` : s;
  if (!/^https?:\/\//i.test(url)) return null;
  return { type: 'image', title: [], props: { source: [[url]] }, format: { display_source: url } };
}

const MD_TABLE_SEP = /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$/;

/** Whether plain text was written as Markdown (a .md file, a chat answer's copy button) rather than ordinary text
 * that happens to contain `-`, `*`, `_` or `~`. One block-level mark or unambiguous inline mark is enough; list or
 * quote lines need at least two, so a single "- 문장" or "2024. 12월" stays as typed. */
export function looksLikeMarkdown(text: string): boolean {
  const lines = text.replace(/\r\n?/g, '\n').split('\n');
  if (lines.some((l) => /^\s{0,3}(#{1,6}\s+\S|```)/.test(l) || /^\s*[-*+]\s+\[[ xX]\]\s/.test(l) || MD_TABLE_SEP.test(l))) return true;
  if (/!?\[[^\]\n]+\]\((https?:\/\/|mailto:)[^)\s]+\)|\*\*[^*\n]+\*\*|`[^`\n]+`|~~[^~\n]+~~/.test(text)) return true;
  return lines.filter((l) => /^\s*([-*+•]|\d{1,3}[.)]|>)\s+\S/.test(l)).length >= 2;
}

/** Plain text that is not Markdown: one text block per line, as typed (blank lines dropped), bare URLs linked. */
export function plainToBlocks(text: string): ParsedBlock[] {
  return text.replace(/\r\n?/g, '\n').split('\n').filter((l) => l.trim()).map((l) => ({ type: 'text' as BlockType, title: linkUrls(l) }));
}

function splitRow(line: string): string[] {
  return line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((c) => c.trim());
}

/** A table block (table > table_row, cells keyed by 4-char column ids) from rows of cell rich text. */
function tableBlock(grid: RichText[][], header: boolean): ParsedBlock | null {
  const n = Math.max(0, ...grid.map((r) => r.length));
  if (!n || !grid.length) return null;
  const cols = Array.from({ length: n }, () => columnId());
  return {
    type: 'table', title: [],
    format: { table_block_column_order: cols, table_block_column_header: header, table_block_row_header: false },
    children: grid.map((r) => ({ type: 'table_row', title: [], props: Object.fromEntries(r.map((rt, i) => [cols[i], rt] as const).filter(([, rt]) => rt.length)) })),
  };
}

export function markdownToBlocks(text: string): ParsedBlock[] {
  const lines = text.replace(/\r\n?/g, '\n').split('\n');
 // drop a single trailing empty line (clipboards usually end with "\n")
  if (lines.length > 1 && lines[lines.length - 1] === '') lines.pop();
  type Entry = { block: ParsedBlock; indent: number };
  const stack: Entry[] = [];
  const out: ParsedBlock[] = [];
  let code: { lang: string; lines: string[]; indent: number } | null = null;
  const push = (b: ParsedBlock, indent: number) => {
    while (stack.length && stack[stack.length - 1].indent >= indent) stack.pop();
    const parent = stack[stack.length - 1];
    if (parent && indent > parent.indent && canHaveChildren(parent.block.type)) (parent.block.children ??= []).push(b);
    else out.push(b);
    stack.push({ block: b, indent });
  };
  for (let li = 0; li < lines.length; li++) {
    const raw = lines[li];
    if (code) {
      if (/^\s*```/.test(raw)) {
        push({ type: 'code', title: [[code.lines.join('\n')]], props: { language: [[codeLanguage(code.lang)]] } }, code.indent);
        code = null;
      } else code.lines.push(raw);
      continue;
    }
    const indentStr = /^(\s*)/.exec(raw)?.[1] ?? '';
    const indent = indentStr.replace(/\t/g, '    ').length;
    const line = raw.trim();
    const fence = /^```\s*([\w+#-]*)\s*$/.exec(line);
    if (fence) {
      code = { lang: fence[1], lines: [], indent };
      continue;
    }
    if (!line) {
      stack.length = 0;
      continue;
    }
    // GFM table: a "| a | b |" row followed by a "|---|---|" separator, then rows until a line without "|"
    if (line.includes('|') && MD_TABLE_SEP.test(lines[li + 1] ?? '')) {
      const grid = [splitRow(line).map(inlineMarkdown)];
      li += 2;
      while (li < lines.length && lines[li].includes('|') && lines[li].trim()) grid.push(splitRow(lines[li++]).map(inlineMarkdown));
      li--;
      const t = tableBlock(grid, true);
      if (t) push(t, indent);
      continue;
    }
    let b: ParsedBlock;
    let m: RegExpExecArray | null;
    if ((m = /^(#{1,6})\s+(.*)$/.exec(line))) {
      const lvl = m[1].length;
      b = { type: lvl === 1 ? 'header' : lvl === 2 ? 'sub_header' : lvl === 3 ? 'sub_sub_header' : 'header_4', title: inlineMarkdown(m[2]) };
    } else if ((m = /^[-*+•]\s+\[([ xX])\]\s+(.*)$/.exec(line))) b = { type: 'to_do', title: inlineMarkdown(m[2]), props: { checked: [[m[1].toLowerCase() === 'x' ? 'Yes' : 'No']] } };
    else if ((m = /^\[([ xX]?)\]\s+(.*)$/.exec(line))) b = { type: 'to_do', title: inlineMarkdown(m[2]), props: { checked: [[m[1].toLowerCase() === 'x' ? 'Yes' : 'No']] } };
    else if ((m = /^[-*+•]\s+(.*)$/.exec(line))) b = { type: 'bulleted_list', title: inlineMarkdown(m[1]) };
    else if ((m = /^(\d{1,3})[.)]\s+(.*)$/.exec(line))) b = { type: 'numbered_list', title: inlineMarkdown(m[2]), ...(m[1] !== '1' ? { format: { list_start_index: Number(m[1]) } } : {}) };
    else if ((m = /^>\s?(.*)$/.exec(line))) b = { type: 'quote', title: inlineMarkdown(m[1]) };
    else if (/^(-{3,}|\*{3,}|_{3,})$/.test(line)) b = { type: 'divider', title: [] };
    else if ((m = /^\$\$(.+)\$\$$/.exec(line))) b = { type: 'equation', title: [[m[1]]] };
    else if ((m = /^!\[[^\]]*\]\((\S+)\)$/.exec(line)) && imageBlock(m[1])) b = imageBlock(m[1])!;
    else b = { type: 'text', title: inlineMarkdown(line) };
    push(b, indent);
  }
  if (code) push({ type: 'code', title: [[code.lines.join('\n')]], props: { language: [[codeLanguage(code.lang)]] } }, code.indent);
  return out;
}

function codeLanguage(lang: string): string {
  const l = lang.toLowerCase();
  const map: Record<string, string> = {
    js: 'JavaScript', javascript: 'JavaScript', ts: 'TypeScript', typescript: 'TypeScript', py: 'Python', python: 'Python', sh: 'Shell', bash: 'Bash',
    json: 'JSON', html: 'HTML', css: 'CSS', sql: 'SQL', java: 'Java', go: 'Go', rust: 'Rust', rs: 'Rust', c: 'C', cpp: 'C++', 'c++': 'C++', cs: 'C#',
    rb: 'Ruby', ruby: 'Ruby', php: 'PHP', swift: 'Swift', kotlin: 'Kotlin', yaml: 'YAML', yml: 'YAML', md: 'Markdown', markdown: 'Markdown', mermaid: 'Mermaid',
    jsx: 'JavaScript', tsx: 'TypeScript', xml: 'XML', diff: 'Diff', docker: 'Docker', dockerfile: 'Docker', graphql: 'GraphQL', scala: 'Scala',
  };
  // VS Code language ids (vscode-editor-data "mode") as well as Markdown fence names
  const vscode: Record<string, string> = {
    typescriptreact: 'TypeScript', javascriptreact: 'JavaScript', shellscript: 'Shell', powershell: 'PowerShell', csharp: 'C#', plaintext: 'Plain Text', jsonc: 'JSON',
  };
  return map[l] ?? vscode[l] ?? (lang ? lang : 'Plain Text');
}

// ------------------------------------------------------------------------------------------------
// HTML → blocks

/** Whether an element keeps its whitespace as typed (CSS white-space: pre / pre-wrap / break-spaces). */
function keepsSpace(e: Element, inherited: boolean): boolean {
  const ws = (e as HTMLElement).style?.whiteSpace ?? '';
  if (ws) return /^(pre|break-spaces)/.test(ws);
  return inherited || e.tagName.toLowerCase() === 'pre';
}

/** Text of a code element line by line: <br> and line <div>s (VS Code's HTML) become newlines. */
function codeText(el: Element): string {
  const kids = Array.from(el.children);
  let text: string;
  // one <div> per line, <div><br></div> for a blank one
  if (kids.length && kids.every((k) => /^(div|p)$/i.test(k.tagName))) text = kids.map((k) => k.textContent ?? '').join('\n');
  else {
    const c = el.cloneNode(true) as HTMLElement;
    c.querySelectorAll('br').forEach((br) => br.replaceWith('\n'));
    text = c.textContent ?? '';
  }
  return text.replace(/\r\n?/g, '\n').replace(/\n$/, '');
}

/** A code editor's HTML (VS Code, other Monaco editors): a monospace block that keeps whitespace exactly. */
function isCodeContainer(e: HTMLElement): boolean {
  return e.style.whiteSpace === 'pre' && /mono|consolas|courier|menlo|monaco/i.test(e.style.fontFamily);
}

function inlineFromHtml(el: Node, anns: Annotation[] = [], pre = false): RichText {
  const rt: RichText = [];
  el.childNodes.forEach((n) => {
    if (n.nodeType === 3) {
      const v = n.nodeValue ?? '';
      // collapse whitespace as the browser displayed it, unless the source kept it (pre / pre-wrap)
      const t = pre ? v.replace(/\r\n?/g, '\n') : v.replace(/[\t\n\r ]+/g, ' ');
      if (t) rt.push(anns.length ? [t, anns] : [t]);
      return;
    }
    if (n.nodeType !== 1) return;
    const e = n as HTMLElement;
    const tag = e.tagName.toLowerCase();
    if (tag === 'br') {
      rt.push(['\n']);
      return;
    }
    if (tag === 'script' || tag === 'style') return;
    if (tag === 'img') return;
    if (tag === 'input') return;
    const next = [...anns];
    const fw = e.style.fontWeight;
    const bold = (tag === 'b' || tag === 'strong' || fw === 'bold' || Number(fw) >= 600) && fw !== 'normal' && Number(fw || 700) >= 600;
    if (bold) next.push(['b']);
    if ((tag === 'i' || tag === 'em' || e.style.fontStyle === 'italic') && e.style.fontStyle !== 'normal') next.push(['i']);
    if (tag === 'u' || /underline/.test(e.style.textDecoration)) next.push(['_']);
    if (tag === 's' || tag === 'del' || tag === 'strike' || /line-through/.test(e.style.textDecoration)) next.push(['s']);
    if (tag === 'code' || tag === 'kbd' || tag === 'samp') next.push(['c']);
    const href = tag === 'a' ? safeHref(e.getAttribute('href')) : null;
    if (href) next.push(['a', href]);
    const eq = e.getAttribute('data-nc-equation');
    if (eq !== null) {
      rt.push([EQUATION_CHAR, [['e', eq]]]);
      return;
    }
    const mention = e.getAttribute('data-nc-mention');
    if (mention) {
      try {
        const ann = JSON.parse(mention) as Annotation;
        rt.push([MENTION_CHAR, [ann]]);
        return;
      } catch {
 /* fall through */
      }
    }
    rt.push(...inlineFromHtml(e, dedupe(next), keepsSpace(e, pre)));
  });
  return rt;
}

function dedupe(anns: Annotation[]): Annotation[] {
  const seen = new Set<string>();
  return anns.filter((a) => {
    const k = a[0] === 'a' ? 'a' : JSON.stringify(a);
    if (seen.has(k)) return false;
    seen.add(k);
    return true;
  });
}

/** Trim the HTML source's formatting whitespace from both ends. &nbsp; is typed space and stays (indentation), except
 * that a block of nothing but whitespace is empty (Word's <p>&nbsp;</p>). Kept-whitespace text loses only newlines. */
function trimRt(rt: RichText, pre = false): RichText {
  if (rt.every((d) => !isAtomDeco(d) && /^\s*$/.test(d[0]))) return [];
  const edge = pre ? /^[\r\n]+$/ : /^[ \t\r\n]*$/;
  const head = pre ? /^[\r\n]+/ : /^[ \t\r\n]+/;
  const tail = pre ? /[\r\n]+$/ : /[ \t\r\n]+$/;
  const v = rt.slice();
  while (v.length && edge.test(v[0][0]) && !annotationsOf(v[0]).length) v.shift();
  if (v.length && !isAtomDeco(v[0])) v[0] = [v[0][0].replace(head, ''), ...(v[0][1] ? [v[0][1]] : [])] as any;
  while (v.length && edge.test(v[v.length - 1][0]) && !annotationsOf(v[v.length - 1]).length) v.pop();
  if (v.length && !isAtomDeco(v[v.length - 1])) {
    const l = v[v.length - 1];
    v[v.length - 1] = [l[0].replace(tail, ''), ...(l[1] ? [l[1]] : [])] as any;
  }
  return v.filter((d) => d[0]);
}

function isAtomDeco(d: [string] | [string, Annotation[]]): boolean {
  return d[0] === MENTION_CHAR || d[0] === EQUATION_CHAR;
}

const BLOCK_TAGS = /^(p|div|h[1-6]|ul|ol|li|pre|blockquote|hr|table|img|figure|details|section|article|header|footer|main)$/;

export function htmlToBlocks(html: string): ParsedBlock[] {
  const doc = new DOMParser().parseFromString(html, 'text/html');
  const walk = (el: Element, listType?: BlockType, pre = false): ParsedBlock[] => {
    const out: ParsedBlock[] = [];
    let inlineBuf: Node[] = [];
    const inline = (e: Node, p = pre) => trimRt(inlineFromHtml(e, [], p), p);
    const flushInline = () => {
      if (!inlineBuf.length) return;
      const wrap = document.createElement('div');
      for (const n of inlineBuf) wrap.appendChild(n.cloneNode(true));
      inlineBuf = [];
      const t = inline(wrap);
      if (length(t)) out.push({ type: 'text', title: t });
    };
    for (const node of Array.from(el.childNodes)) {
      // comments (Windows clipboard <!--StartFragment-->, Word <!--[if …]-->) and other non-element nodes carry no content
      if (node.nodeType !== 1 && node.nodeType !== 3) continue;
      if (node.nodeType === 3 || (node.nodeType === 1 && !BLOCK_TAGS.test((node as Element).tagName.toLowerCase()))) {
        if (node.nodeType === 1 && (node as Element).tagName.toLowerCase() === 'br') {
          flushInline();
          continue;
        }
        if (node.nodeType === 1 && (node as HTMLElement).querySelector?.('p,div,ul,ol,h1,h2,h3,h4,pre,blockquote,li,table')) {
 // inline wrapper around block content (e.g. Google Docs <b id="docs-internal-guid">)
          flushInline();
          out.push(...walk(node as Element, listType, keepsSpace(node as Element, pre)));
          continue;
        }
        inlineBuf.push(node);
        continue;
      }
      flushInline();
      const child = node as HTMLElement;
      const tag = child.tagName.toLowerCase();
      const p = keepsSpace(child, pre);
      if (/^h[1-6]$/.test(tag)) {
        const lvl = Number(tag[1]);
        out.push({ type: lvl === 1 ? 'header' : lvl === 2 ? 'sub_header' : lvl === 3 ? 'sub_sub_header' : 'header_4', title: inline(child, p) });
      } else if (tag === 'ul' || tag === 'ol') {
        out.push(...walk(child, tag === 'ul' ? 'bulleted_list' : 'numbered_list', p));
      } else if (tag === 'li') {
        const cb = child.querySelector(':scope > input[type=checkbox], :scope > p > input[type=checkbox], :scope > label > input[type=checkbox]') as HTMLInputElement | null;
        const textPart = child.cloneNode(true) as HTMLElement;
        textPart.querySelectorAll(':scope > ul, :scope > ol').forEach((x) => x.remove());
        const nested = Array.from(child.querySelectorAll(':scope > ul, :scope > ol'));
        const isTodo = !!cb || child.classList.contains('task-list-item') || listType === 'to_do' || child.closest('.to-do-list') !== null;
        // an item made of paragraphs (<li><p>a</p><p>b</p></li>): the first is the item's text, the rest its children
        let title: RichText;
        const kids: ParsedBlock[] = [];
        if (textPart.querySelector(':scope > :is(p, div, pre, blockquote, h1, h2, h3, h4, h5, h6, table, figure)')) {
          const inner = walk(textPart, undefined, p);
          const head = inner[0] && TEXT_BLOCKS.has(inner[0].type) && inner[0].type !== 'code' ? inner.shift()! : null;
          title = head?.title ?? [];
          if (head?.children) kids.push(...head.children);
          kids.push(...inner);
        } else title = inline(textPart, p);
        const b: ParsedBlock = isTodo
          ? { type: 'to_do', title, props: { checked: [[cb?.checked || child.querySelector('.checkbox-on') ? 'Yes' : 'No']] } }
          : { type: listType ?? 'bulleted_list', title };
        for (const n of nested) kids.push(...walk(n, n.tagName.toLowerCase() === 'ul' ? 'bulleted_list' : 'numbered_list', p));
        if (kids.length) b.children = kids;
        out.push(b);
      } else if (tag === 'blockquote') {
        const inner = walk(child, undefined, p);
        if (inner.length <= 1) out.push({ type: 'quote', title: inner[0]?.title ?? inline(child, p) });
        else out.push({ type: 'quote', title: inner[0].title, children: inner.slice(1) });
      } else if (tag === 'pre' || isCodeContainer(child)) {
        const codeEl = child.querySelector('code');
        const lang = /language-([\w+#-]+)/.exec(codeEl?.className ?? child.className)?.[1] ?? '';
        out.push({ type: 'code', title: [[codeText(child)]], props: { language: [[codeLanguage(lang)]] } });
      } else if (tag === 'hr') out.push({ type: 'divider', title: [] });
      else if (tag === 'img') {
        const img = imageBlock(child.getAttribute('src'));
        if (img) out.push(img);
      } else if (tag === 'figure') {
        const img = imageBlock(child.querySelector('img')?.getAttribute('src'));
        if (img) out.push(img);
        else out.push(...walk(child, listType, p));
      } else if (tag === 'details') {
        const summary = child.querySelector(':scope > summary');
        const rest = child.cloneNode(true) as HTMLElement;
        rest.querySelector(':scope > summary')?.remove();
        out.push({ type: 'toggle', title: summary ? inline(summary, p) : [], children: walk(rest, undefined, p) });
      } else if (tag === 'table') {
        // rows of this table only (not of a table nested in a cell); empty rows (Excel's blank lines) are left out
        const rows = Array.from(child.querySelectorAll('tr')).filter((tr) => tr.closest('table') === child);
        const cellsOf = (tr: Element) => Array.from(tr.children).filter((c) => /^t[dh]$/i.test(c.tagName));
        const grid = rows.map((tr) => cellsOf(tr).map((c) => inline(c, keepsSpace(c, p)))).filter((r) => r.some((rt) => rt.length));
        const first = rows.find((tr) => cellsOf(tr).length);
        const header = !!first && (first.closest('thead') !== null || cellsOf(first).every((c) => c.tagName.toLowerCase() === 'th'));
        const t = tableBlock(grid, header);
        if (t) out.push(t);
      } else if (tag === 'p' || !child.querySelector('p,div,ul,ol,h1,h2,h3,h4,h5,h6,pre,blockquote,hr,table,img,li')) {
        const t = inline(child, p);
        if (length(t) || tag === 'p') out.push({ type: 'text', title: t });
      } else out.push(...walk(child, listType, p));
    }
    flushInline();
    return out;
  };
  const blocks = walk(doc.body);
 // drop empty paragraphs that only separated content
  return blocks.filter((b, i) => b.type !== 'text' || length(b.title) > 0 || (b.children?.length ?? 0) > 0 || (i > 0 && i < blocks.length - 1 && false));
}

// ------------------------------------------------------------------------------------------------
// blocks → clipboard

function escapeHtml(s: string): string {
  return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

function atomText(a: Annotation): string {
  switch (a[0]) {
    case 'p': {
      const b = records.get<BlockRecord>('block', a[1] as string);
      return toPlainText(b?.properties?.title) || '제목 없음';
    }
    case 'u': {
      const u = records.get<any>('lit_user', a[1] as string);
      return `@${u?.name || u?.email || '알 수 없는 사용자'}`;
    }
    case 'g': {
      const space = records.get<any>('space', (a[2] as string | undefined) ?? '');
      const g = ((space?.settings?.groups ?? []) as { id: string; name?: string }[]).find((x) => x.id === a[1]);
      return `@${g?.name || '삭제된 그룹'}`;
    }
    case 'd':
      return `@${formatDateValue(a[1] as DateValue)}`;
    case 'e':
      return String(a[1]);
    case 'lm':
      return (a[1] as any)?.href ?? '';
    default:
      return '';
  }
}

export function richTextToHtml(rt: RichText): string {
  return rt.map((d) => {
    const anns = annotationsOf(d);
    const atom = anns.find((a) => ['p', 'u', 'd', 'e', 'lm'].includes(a[0]));
    if (atom) {
      if (atom[0] === 'e') return `<span data-nc-equation="${escapeHtml(String(atom[1]))}">${escapeHtml(String(atom[1]))}</span>`;
      const data = escapeHtml(JSON.stringify(atom));
      if (atom[0] === 'p') return `<a href="${escapeHtml(location.origin + pageUrl(atom[1] as string))}" data-nc-mention="${data}">${escapeHtml(atomText(atom))}</a>`;
      if (atom[0] === 'lm') return `<a href="${escapeHtml(atomText(atom))}">${escapeHtml(atomText(atom))}</a>`;
      return `<span data-nc-mention="${data}">${escapeHtml(atomText(atom))}</span>`;
    }
    let s = escapeHtml(d[0]).replace(/\n/g, '<br>');
    for (const a of anns) {
      if (a[0] === 'b') s = `<strong>${s}</strong>`;
      else if (a[0] === 'i') s = `<em>${s}</em>`;
      else if (a[0] === '_') s = `<u>${s}</u>`;
      else if (a[0] === 's') s = `<s>${s}</s>`;
      else if (a[0] === 'c') s = `<code>${s}</code>`;
      else if (a[0] === 'a') s = `<a href="${escapeHtml(String(a[1]))}">${s}</a>`;
    }
    return s;
  }).join('');
}

function rtToMarkdown(rt: RichText): string {
  return rt.map((d) => {
    const anns = annotationsOf(d);
    const atom = anns.find((a) => ['p', 'u', 'd', 'e', 'lm'].includes(a[0]));
    if (atom) {
      if (atom[0] === 'e') return `$$${atom[1]}$$`;
      if (atom[0] === 'p') return `[${atomText(atom)}](${location.origin}${pageUrl(atom[1] as string)})`;
      return atomText(atom);
    }
    let s = d[0];
    if (!s.trim()) return s;
    for (const a of anns) {
      if (a[0] === 'b') s = `**${s}**`;
      else if (a[0] === 'i') s = `*${s}*`;
      else if (a[0] === 'c') s = `\`${s}\``;
      else if (a[0] === 's') s = `~~${s}~~`;
      else if (a[0] === 'a') s = `[${s}](${a[1]})`;
    }
    return s;
  }).join('');
}

/** A table block's cells, row by row (rows are its table_row children, cells keyed by column id). */
function tableCells(b: ParsedBlock): RichText[][] {
  const cols = (b.format?.table_block_column_order as string[] | undefined) ?? [];
  return (b.children ?? []).filter((r) => r.type === 'table_row').map((r) => cols.map((c) => (r.props?.[c] as RichText | undefined) ?? []));
}

/** GFM table. Markdown tables always have a header row, so the first row is it; `|` and line breaks are escaped. */
function tableToMarkdown(b: ParsedBlock): string {
  const cells = tableCells(b);
  if (!cells.length) return '';
  const rows = cells.map((r) => `| ${r.map((rt) => rtToMarkdown(rt).replace(/\|/g, '\\|').replace(/\n/g, '<br>')).join(' | ')} |`);
  return [rows[0], `|${' --- |'.repeat(cells[0].length)}`, ...rows.slice(1)].join('\n');
}

function tableToHtml(b: ParsedBlock): string {
  const rows = tableCells(b);
  if (!rows.length) return '';
  const colHeader = !!b.format?.table_block_column_header;
  const rowHeader = !!b.format?.table_block_row_header;
  const tr = (r: RichText[], head: boolean) => `<tr>${r.map((rt, i) => {
    const tag = head || (rowHeader && i === 0) ? 'th' : 'td';
    return `<${tag}>${richTextToHtml(rt)}</${tag}>`;
  }).join('')}</tr>`;
  const head = colHeader ? `<thead>${tr(rows[0], true)}</thead>` : '';
  return `<table>${head}<tbody>${rows.slice(colHeader ? 1 : 0).map((r) => tr(r, false)).join('')}</tbody></table>`;
}

export function blockToMarkdown(b: ParsedBlock, depth: number, index = 1): string {
  const pad = '    '.repeat(depth);
  if (b.type === 'table') return pad + tableToMarkdown(b).replace(/\n/g, `\n${pad}`);
  const t = rtToMarkdown(b.title);
  let line: string;
  switch (b.type) {
    case 'header': line = `# ${t}`; break;
    case 'sub_header': line = `## ${t}`; break;
    case 'sub_sub_header': line = `### ${t}`; break;
    case 'header_4': line = `#### ${t}`; break;
    case 'bulleted_list': line = `- ${t}`; break;
    case 'numbered_list': line = `${index}. ${t}`; break;
    case 'to_do': line = `- [${(b.props?.checked as any)?.[0]?.[0] === 'Yes' ? 'x' : ' '}] ${t}`; break;
    case 'toggle': line = `- ${t}`; break;
    case 'quote': line = `> ${t}`; break;
    case 'callout': line = `> ${t}`; break;
    case 'divider': line = '---'; break;
    case 'equation': line = `$$${toPlainText(b.title)}$$`; break;
    case 'code': line = '```' + ((b.props?.language as any)?.[0]?.[0] ?? '') + '\n' + toPlainText(b.title) + '\n```'; break;
    case 'image': line = `![](${(b.props?.source as any)?.[0]?.[0] ?? b.format?.display_source ?? ''})`; break;
    default: line = t;
  }
  let n = 0;
  const kids = (b.children ?? []).map((c) => blockToMarkdown(c, depth + 1, c.type === 'numbered_list' ? ++n : (n = 0, 1))).join('\n');
  return pad + line.replace(/\n/g, `\n${pad}`) + (kids ? '\n' + kids : '');
}

export function blocksToMarkdown(blocks: ParsedBlock[]): string {
  let n = 0;
  return blocks.map((b) => blockToMarkdown(b, 0, b.type === 'numbered_list' ? ++n : (n = 0, 1))).join('\n');
}

export function blocksToHtml(blocks: ParsedBlock[]): string {
  const out: string[] = [];
  let i = 0;
  while (i < blocks.length) {
    const b = blocks[i];
    const listTag = b.type === 'bulleted_list' || b.type === 'to_do' || b.type === 'toggle' ? 'ul' : b.type === 'numbered_list' ? 'ol' : null;
    if (listTag) {
      const items: string[] = [];
      while (i < blocks.length && (listTag === 'ol' ? blocks[i].type === 'numbered_list' : ['bulleted_list', 'to_do', 'toggle'].includes(blocks[i].type))) {
        const it = blocks[i];
        const check = it.type === 'to_do' ? `<input type="checkbox" disabled${(it.props?.checked as any)?.[0]?.[0] === 'Yes' ? ' checked' : ''}> ` : '';
        items.push(`<li>${check}${richTextToHtml(it.title)}${it.children?.length ? blocksToHtml(it.children) : ''}</li>`);
        i++;
      }
      out.push(`<${listTag}>${items.join('')}</${listTag}>`);
      continue;
    }
    const inner = richTextToHtml(b.title);
    const kids = b.children?.length ? blocksToHtml(b.children) : '';
    switch (b.type) {
      case 'header': out.push(`<h1>${inner}</h1>${kids}`); break;
      case 'sub_header': out.push(`<h2>${inner}</h2>${kids}`); break;
      case 'sub_sub_header': out.push(`<h3>${inner}</h3>${kids}`); break;
      case 'header_4': out.push(`<h4>${inner}</h4>${kids}`); break;
      case 'quote': case 'callout': out.push(`<blockquote>${inner}${kids}</blockquote>`); break;
      case 'divider': out.push('<hr>'); break;
      case 'table': out.push(tableToHtml(b)); break;
      case 'code': out.push(`<pre><code class="language-${escapeHtml(((b.props?.language as any)?.[0]?.[0] ?? '').toLowerCase())}">${escapeHtml(toPlainText(b.title))}</code></pre>`); break;
      case 'image': out.push(`<img src="${escapeHtml((b.props?.source as any)?.[0]?.[0] ?? b.format?.display_source ?? '')}">`); break;
      case 'equation': out.push(`<p><span data-nc-equation="${escapeHtml(toPlainText(b.title))}">${escapeHtml(toPlainText(b.title))}</span></p>`); break;
      default: out.push(`<p>${inner || '<br>'}</p>${kids}`);
    }
    i++;
  }
  return out.join('');
}

function toParsed(id: string): ParsedBlock | null {
  const b = getBlock(id);
  if (!b || b.alive === false) return null;
  const { title, ...props } = (b.properties ?? {}) as Record<string, any>;
  return {
    type: b.type,
    title: (title as RichText) ?? [],
    props: Object.keys(props).length ? props : undefined,
    format: b.format,
    children: (b.type === 'page' ? [] : (b.content ?? []).map(toParsed).filter(Boolean)) as ParsedBlock[],
  };
}

function writeClipboard(e: ClipboardEvent | null, payload: { plain: string; html: string; json: string }) {
  if (e?.clipboardData) {
    e.clipboardData.setData('text/plain', payload.plain);
    e.clipboardData.setData('text/html', payload.html);
    e.clipboardData.setData(BLOCKS_MIME, payload.json);
    e.preventDefault();
    return;
  }
  try {
    void navigator.clipboard?.write([new ClipboardItem({ 'text/plain': new Blob([payload.plain], { type: 'text/plain' }), 'text/html': new Blob([payload.html], { type: 'text/html' }) })]);
  } catch {
    void navigator.clipboard?.writeText(payload.plain);
  }
}

/** Serialize selected blocks (block selection copy / cut). */
export function copyBlocks(ids: string[], e: ClipboardEvent | null) {
  const parsed = ids.map(toParsed).filter(Boolean) as ParsedBlock[];
 // `src`: the copied blocks themselves, for "Paste and mirror".
  writeClipboard(e, { plain: blocksToMarkdown(parsed), html: blocksToHtml(parsed), json: JSON.stringify({ v: 1, blocks: parsed, src: ids }) });
}

/**
 * Copy of a text selection across blocks: the covered blocks as a tree, the first and last cut to the selected
 * text. Blocks wholly inside keep all their children (a closed toggle's too); the first block and the last block's
 * ancestors keep only the covered ones.
 */
export function copyTextSpan(span: { start: { blockId: string; offset: number }; end: { blockId: string; offset: number }; ids: string[] }, e: ClipboardEvent) {
  const inSpan = new Set(span.ids);
  const partial = new Set([span.start.blockId]);
  for (let b = getBlock(span.end.blockId); b && inSpan.has(b.id); b = b.parent_table === 'block' ? getBlock(b.parent_id) : undefined) partial.add(b.id);
  const build = (id: string): ParsedBlock | null => {
    const p = toParsed(id);
    if (!p) return null;
    if (id === span.end.blockId) p.title = slice(p.title, 0, span.end.offset);
    if (id === span.start.blockId) p.title = slice(p.title, span.start.offset);
    if (partial.has(id)) p.children = (getBlock(id)?.content ?? []).filter((k) => inSpan.has(k)).map(build).filter(Boolean) as ParsedBlock[];
    return p;
  };
  const roots = span.ids.filter((id) => {
    const b = getBlock(id);
    return !(b?.parent_table === 'block' && inSpan.has(b.parent_id));
  });
  const parsed = roots.map(build).filter(Boolean) as ParsedBlock[];
  writeClipboard(e, { plain: blocksToMarkdown(parsed), html: blocksToHtml(parsed), json: JSON.stringify({ v: 1, blocks: parsed }) });
}

/** Copy of a text selection inside one leaf: the partial rich text as a single block. */
export function copyTextRange(blockId: string, property: string, start: number, end: number, e: ClipboardEvent) {
  const b = getBlock(blockId);
  const value = (property === 'title' ? titleOf(blockId) : ((b?.properties as any)?.[property] ?? [])) as RichText;
  const part = slice(value, start, end);
  const isCode = b?.type === 'code';
  const plain = isCode ? toPlainText(part) : rtToMarkdown(part);
  e.clipboardData?.setData('text/plain', plain);
  e.clipboardData?.setData('text/html', isCode ? `<code>${escapeHtml(toPlainText(part))}</code>` : richTextToHtml(part));
  e.clipboardData?.setData(BLOCKS_MIME, JSON.stringify({ v: 1, text: part }));
  e.preventDefault();
}

// ------------------------------------------------------------------------------------------------
// paste

function createTree(tx: any, blocks: ParsedBlock[], parentId: string, parentTable: any, after?: string): string[] {
  const ids: string[] = [];
  let prev = after;
  for (const b of blocks) {
    const id = newId();
    const props = b.type === 'to_do' && !b.props?.checked ? { ...(b.props ?? {}), checked: [['No']] } : b.props;
    createBlockIn(tx, { id, type: b.type, parentId, parentTable, after: prev, title: b.title, properties: props, format: b.format });
    // after this transaction: the image block exists to receive the upload
    if (b.upload) { const src = b.upload; setTimeout(() => void uploadDataImage(id, src, parentTable === 'block' ? parentId : undefined), 0); }
    if (b.children?.length) createTree(tx, b.children, id, 'block');
    ids.push(id);
    prev = id;
  }
  return ids;
}

/** Upload a pasted data: image (Word, web pages) into its image block, so the block holds a file URL and not the bytes. */
async function uploadDataImage(id: string, dataUrl: string, parentBlockId?: string) {
  try {
    const m = /^data:([^;,]+)((?:;[^;,]*)*),(.*)$/s.exec(dataUrl);
    if (!m) throw new Error('이미지 형식을 읽을 수 없습니다');
    const bytes = /;base64/i.test(m[2]) ? Uint8Array.from(atob(m[3]), (c) => c.charCodeAt(0)) : new TextEncoder().encode(decodeURIComponent(m[3]));
    const ext = (m[1].split('/')[1] ?? 'png').replace('jpeg', 'jpg').replace(/\+xml$/, '');
    const res = await uploadFile(new Blob([bytes], { type: m[1] }), `image.${ext}`, useSession.getState().spaceId ?? undefined, parentBlockId);
    if (getBlock(id)?.alive === false) return;
    run('paste.uploadFile', (tx) => {
      tx.set('block', id, ['properties', 'source'], [[res.url]]);
      tx.update('block', id, ['format'], { display_source: res.url, file_name: res.name, file_size: res.size });
    });
  } catch (err) {
    useUI.getState().toast(`이미지 업로드 실패: ${(err as Error).message}`);
  }
}

/** VS Code (and its forks) put the editor language on the clipboard: `{"mode":"typescript"}`. */
function vscodeMode(data: DataTransfer): string | null {
  try {
    const mode = JSON.parse(data.getData('vscode-editor-data') || 'null')?.mode;
    return typeof mode === 'string' ? mode : null;
  } catch {
    return null;
  }
}

const HTML_CONTENT_RE = /<(p|h[1-6]|ul|ol|li|pre|blockquote|div|br|table|tr|td|strong|b|em|i|u|s|a|span|code|img|font)[\s>/]/i;

/** Blocks from what another app put on the clipboard (no internal block JSON):
 * code copied in VS Code → a code block (Markdown files → Markdown), HTML → its structure, plain text → Markdown only
 * when it was written as Markdown, otherwise line by line as typed. */
export function externalBlocks(data: DataTransfer): ParsedBlock[] {
  const plain = data.getData('text/plain');
  const html = data.getData('text/html');
  const mode = vscodeMode(data);
  if (mode && plain) {
    if (mode === 'markdown') return markdownToBlocks(plain);
    const text = plain.replace(/\r\n?/g, '\n').replace(/\n+$/, '');
    // part of one line is a word or a name, not a snippet: it goes in as text
    if (!text.includes('\n')) return plainToBlocks(text.trim());
    return [{ type: 'code', title: [[text]], props: { language: [[codeLanguage(mode)]] } }];
  }
  if (html && HTML_CONTENT_RE.test(html)) {
    try {
      const blocks = htmlToBlocks(html);
      if (blocks.length || !plain) return blocks;
    } catch (err) {
      // HTML this parser cannot read must not lose the paste: say so and fall back to the plain text
      console.error('붙여넣기: HTML을 읽지 못했습니다', err, html.slice(0, 2000));
      if (!plain) throw err;
      useUI.getState().toast('서식을 읽지 못해 일반 텍스트로 붙여 넣었습니다');
    }
  }
  if (!plain) return [];
  return looksLikeMarkdown(plain) ? markdownToBlocks(plain) : plainToBlocks(plain);
}

/** A paste that failed after the browser's own paste was cancelled: nothing went in, so tell the user. */
export function pasteFailed(err: unknown) {
  console.error('붙여넣기 실패', err);
  useUI.getState().toast(`붙여 넣지 못했습니다: ${(err as Error)?.message ?? err}`);
}

/** A block as text, for pasting into a single-text field (a property, a caption). */
function flatTitle(b: ParsedBlock): RichText {
  if (b.type !== 'table') return b.title;
  const cols = (b.format?.table_block_column_order as string[] | undefined) ?? [];
  return [[(b.children ?? []).map((r) => cols.map((c) => toPlainText(r.props?.[c] as RichText | undefined)).join('\t')).join('\n')]];
}

/** Copied blocks that still exist (same workspace, alive): what "Paste and mirror" can sync to. */
function syncSources(internal: { src?: unknown } | null): string[] {
  const ids = Array.isArray(internal?.src) ? (internal!.src as unknown[]).filter((x): x is string => typeof x === 'string') : [];
  const blocks = ids.map((id) => getBlock(id));
  if (!ids.length || blocks.some((b) => !b || b.alive === false) || new Set(blocks.map((b) => b!.parent_id)).size !== 1) return [];
  return ids;
}

/** Block paste menu after pasting copied blocks: "Paste and mirror" turns the copy into a synced
 * block — the originals are wrapped in a synced block (unless they already are one) and the pasted blocks are
 * replaced by a synced copy of it. "Dismiss" keeps the plain copy. */
function offerPasteAndSync(srcIds: string[], pastedIds: string[]) {
  if (!srcIds.length || !pastedIds.length) return;
  setTimeout(() => {
    const el = document.querySelector<HTMLElement>(`.lit-page-content [data-block-id="${pastedIds[pastedIds.length - 1]}"]`);
    if (!el) return;
    const r = el.getBoundingClientRect();
    void import('../../components/Menu.tsx').then(({ openMenu }) => {
 // no backdrop: the page stays clickable; the next click elsewhere or a typed key dismisses the menu
      const close = openMenu(new DOMRect(r.left, r.bottom, 0, 0), {
        width: 240,
 initialActive: -1, // nothing highlighted: Enter / typing go on as usual until an action is picked
        sections: [{ title: '추천 작업', items: [
          { label: '붙여 넣고 동기화', icon: 'blockSync', onSelect: () => pasteAndSync(srcIds, pastedIds) },
          { label: '닫기', icon: 'close', onSelect: () => undefined },
        ] }],
      }, { placement: 'bottom-start', offset: 4, backdrop: 'none', onClose: () => off() });
      const onDown = (e: Event) => { if (!(e.target as HTMLElement | null)?.closest?.('.lit-overlay-container')) close(); };
      const onKey = (e: KeyboardEvent) => { if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp' && e.key !== 'Enter') close(); };
      const off = () => { window.removeEventListener('mousedown', onDown, true); window.removeEventListener('keydown', onKey, true); };
      window.addEventListener('mousedown', onDown, true);
      window.addEventListener('keydown', onKey, true);
    });
  }, 30);
}

export function pasteAndSync(srcIds: string[], pastedIds: string[]) {
  const src = srcIds.map((id) => getBlock(id)).filter((b): b is BlockRecord => !!b && b.alive !== false);
  const anchor = getBlock(pastedIds[0]);
  if (!src.length || !anchor) return;
  const first = src[0];
  let containerId = first.type === 'transclusion_container' && src.length === 1 ? first.id : '';
  const refId = newId();
  run('blockPasteActions.createTransclusion', (tx) => {
    if (!containerId) {
      containerId = newId();
      createBlockIn(tx, { id: containerId, type: 'transclusion_container', parentId: first.parent_id, parentTable: first.parent_table as any, before: first.id });
      moveBlocksIn(tx, src.map((b) => b.id), { parentId: containerId, parentTable: 'block' });
    }
    createBlockIn(tx, {
      id: refId, type: 'transclusion_reference', parentId: anchor.parent_id, parentTable: anchor.parent_table as any, before: anchor.id,
      format: { transclusion_reference_pointer: { id: containerId, table: 'block', spaceId: first.space_id } } as any,
    });
    deleteBlocksIn(tx, pastedIds);
  });
  useEditor.getState().selectBlocks([refId], refId);
}

function readInternal(data: DataTransfer): { blocks?: ParsedBlock[]; text?: RichText; src?: string[] } | null {
  const raw = data.getData(BLOCKS_MIME);
  if (!raw) return null;
  try {
    const v = JSON.parse(raw);
    if (Array.isArray(v)) return { blocks: v };
    return v;
  } catch {
    return null;
  }
}

const URL_RE = /^(https?:\/\/|mailto:)\S+$/i;

function imageFiles(data: DataTransfer): File[] {
  const out: File[] = [];
  for (const f of Array.from(data.files ?? [])) out.push(f);
  if (!out.length) for (const it of Array.from(data.items ?? [])) if (it.kind === 'file') { const f = it.getAsFile(); if (f) out.push(f); }
  return out;
}

/** Upload files and insert image/video/audio/pdf/file blocks after `afterId` (an empty text block is replaced). */
export async function insertFiles(files: File[], afterId: string | null, parent: { id: string; table: string }) {
  const spaceId = useSession.getState().spaceId ?? undefined;
  const target = afterId ? getBlock(afterId) : undefined;
  const replaceEmpty = !!target && target.type === 'text' && length(target.properties?.title as RichText | undefined) === 0 && !(target.content?.length);
  let prev = afterId ?? undefined;
  let first = true;
  for (const f of files) {
    const kind: BlockType = f.type.startsWith('image/') ? 'image' : f.type.startsWith('video/') ? 'video' : f.type.startsWith('audio/') ? 'audio' : f.type === 'application/pdf' ? 'pdf' : 'file';
    let res: Awaited<ReturnType<typeof uploadFile>>;
    try {
      res = await uploadFile(f, f.name || `${kind}.${(f.type.split('/')[1] ?? 'bin').replace('jpeg', 'jpg')}`, spaceId, parent.table === 'block' ? parent.id : undefined);
    } catch (err) {
      useUI.getState().toast(`업로드 실패: ${(err as Error).message}`);
      continue;
    }
    const props: Record<string, any> = { source: [[res.url]], ...(kind === 'file' || kind === 'pdf' ? { title: [[f.name || res.name]] } : {}) };
    const fmt = { display_source: res.url, file_name: res.name, file_size: res.size };
    run('paste.uploadFile', (tx) => {
      if (first && replaceEmpty && target) {
        tx.update('block', target.id, [], { type: kind });
        for (const [k, v] of Object.entries(props)) tx.set('block', target.id, ['properties', k], v);
        tx.update('block', target.id, ['format'], fmt);
        prev = target.id;
      } else {
        prev = createBlockIn(tx, { id: newId(), type: kind, parentId: parent.id, parentTable: parent.table as any, after: prev, properties: props, format: fmt });
      }
    });
    first = false;
  }
  if (prev) {
 // a trailing empty text block keeps typing flowing after pasted media
    useEditor.getState().selectBlocks([prev], prev);
  }
}

export function pasteIntoBlock(blockId: string, property: string, api: LeafApi, data: DataTransfer, opts?: { plain?: boolean }) {
  const sel = api.selection() ?? { start: 0, end: 0 };
  const value = api.value();
  const b = getBlock(blockId);
  if (!b) return;
  const isCode = b.type === 'code';
  const plain = data.getData('text/plain');
 // ⌘⇧V “paste without formatting”: only plain text, with no Markdown, link menu, or block structure parsing
  const plainOnly = !!opts?.plain;
  const html = plainOnly ? '' : data.getData('text/html');
  const internal = plainOnly ? null : readInternal(data);

 // images / files from the clipboard
  const files = plainOnly ? [] : imageFiles(data);
  if (files.length && !plain && !internal) {
    void insertFiles(files, blockId, { id: b.parent_id, table: b.parent_table });
    return;
  }

 // code blocks take plain text verbatim
  if (isCode) {
    const text = plain || (internal?.text ? toPlainText(internal.text) : '');
    let next = deleteRange(value, sel.start, sel.end);
    next = insertText(next, sel.start, text, []);
    commitText(blockId, property, next, sel.start + text.length, { coalesce: false, action: 'paste' });
    useEditor.getState().requestFocus(blockId, sel.start + text.length, { property });
    return;
  }

  const url = plainOnly ? '' : plain?.trim();
 // URL pasted over a selection → link it (ed-paste-url-on-selection)
  if (url && URL_RE.test(url) && sel.start !== sel.end && !internal) {
    void import('./inline/LinkPopups.tsx').then(({ linkSelectionWithUrl }) => linkSelectionWithUrl({ blockId, property, start: sel.start, end: sel.end }, url));
    return;
  }
 // bare URL at the caret → link + "Paste as" menu
  if (url && URL_RE.test(url) && !internal && property === 'title' && !html.includes('<img')) {
    void import('./inline/PasteMenu.tsx').then(({ pasteUrlWithMenu }) => pasteUrlWithMenu(blockId, property, sel.start, sel.end, url));
    return;
  }

  let blocks: ParsedBlock[] | null = null;
  let single: RichText | null = null;
  if (internal?.text) single = internal.text;
  else if (internal?.blocks) blocks = internal.blocks;
  else if (plain && plainOnly) blocks = plain.replace(/\r\n?/g, '\n').split('\n').map((line) => ({ type: 'text' as BlockType, title: line ? [[line]] as RichText : [] }));
  else if (!plainOnly) blocks = externalBlocks(data);

 // copied blocks pasted into an empty text block: they replace it as standalone blocks, with "Paste and mirror"
 // (also for a single copied paragraph — a block copy, not a text copy)
  const sources = internal?.blocks ? syncSources(internal) : [];
  const syncPaste = sources.length > 0 && property === 'title' && b.type === 'text' && length(value) === 0 && !(b.content?.length) && !!blocks?.length;
  if (!syncPaste && blocks && blocks.length === 1 && TEXT_BLOCKS.has(blocks[0].type) && !blocks[0].children?.length && blocks[0].type === 'text') single = blocks[0].title;
  if (property !== 'title' && blocks) single = blocks.flatMap((x, i) => (i ? [['\n'] as [string], ...flatTitle(x)] : flatTitle(x)));

  if (single || !blocks || !blocks.length) {
    const ins: RichText = single ?? [[plain.replace(/\r?\n/g, property === 'title' ? '\n' : '\n')]];
    let next = deleteRange(value, sel.start, sel.end);
    const caret = sel.start + length(ins);
    next = ins.length === 1 && !ins[0][1] ? insertText(next, sel.start, ins[0][0], annotationsAt(value, sel.start)) : insertRich(next, sel.start, ins);
    commitText(blockId, property, next, caret, { coalesce: false, action: 'paste' });
    useEditor.getState().requestFocus(blockId, caret, { property });
    return;
  }

  if (syncPaste && blocks) {
    let pasted: string[] = [];
    run('paste', (tx) => {
      pasted = createTree(tx, blocks!, b.parent_id, b.parent_table, blockId);
      deleteBlocksIn(tx, [blockId]);
    });
    if (pasted.length) useEditor.getState().selectBlocks(pasted, pasted[0]);
    offerPasteAndSync(sources, pasted);
    return;
  }

 // multi-block paste: the first block merges into the caret position, the rest follow;
 // text after the caret moves to the end of the last pasted text block
  const before = slice(titleOf(blockId), 0, sel.start);
  const after = slice(titleOf(blockId), sel.end);
  const [first, ...rest] = blocks;
  let lastId = blockId;
  let caretBlock = blockId;
  let caretOffset = 0;
  run('paste', (tx) => {
    const firstIsText = TEXT_BLOCKS.has(first.type) && first.type !== 'code';
    let restBlocks = rest;
    if (firstIsText) {
      setTitle(tx, blockId, [...before, ...first.title]);
      if (length(before) === 0 && first.type !== b.type && b.type === 'text') {
        tx.update('block', blockId, [], { type: first.type });
        if (first.props) for (const [k, v] of Object.entries(first.props)) tx.set('block', blockId, ['properties', k], v);
        if (first.format) tx.update('block', blockId, ['format'], first.format);
      }
      if (first.children?.length) createTree(tx, first.children, blockId, 'block');
      caretOffset = length(before) + length(first.title);
    } else {
      setTitle(tx, blockId, before);
      restBlocks = blocks!;
    }
    const ids = createTree(tx, restBlocks, b.parent_id, b.parent_table, blockId);
    lastId = ids[ids.length - 1] ?? blockId;
    const last = restBlocks[restBlocks.length - 1];
    if (ids.length && last && TEXT_BLOCKS.has(last.type) && last.type !== 'code') {
      caretBlock = lastId;
      caretOffset = length(last.title);
      if (length(after)) setTitle(tx, lastId, [...last.title, ...after]);
    } else if (length(after)) {
 // non-text last block: the remainder becomes its own text block
      const tailId = newId();
      createBlockIn(tx, { id: tailId, type: 'text', parentId: b.parent_id, parentTable: b.parent_table as any, after: lastId, title: after });
      caretBlock = tailId;
      caretOffset = 0;
    } else if (ids.length) {
      caretBlock = lastId;
      caretOffset = last && TEXT_BLOCKS.has(last.type) ? length(last.title) : 0;
    }
  });
  const cb = getBlock(caretBlock);
  if (cb && TEXT_BLOCKS.has(cb.type)) useEditor.getState().requestFocus(caretBlock, caretOffset);
  else useEditor.getState().selectBlocks([caretBlock], caretBlock);
}

/** Paste while blocks are selected (block selection mode): insert after the last selected block. */
export function pasteAfterBlocks(ids: string[], data: DataTransfer) {
  const last = getBlock(ids[ids.length - 1]);
  if (!last) return;
  const internal = readInternal(data);
  const files = imageFiles(data);
  if (files.length && !internal && !data.getData('text/plain')) {
    void insertFiles(files, last.id, { id: last.parent_id, table: last.parent_table });
    return;
  }
  const blocks = internal?.blocks ?? (internal?.text ? [{ type: 'text' as BlockType, title: internal.text }] : externalBlocks(data));
  if (!blocks.length) return;
  let ids2: string[] = [];
  run('paste', (tx) => { ids2 = createTree(tx, blocks, last.parent_id, last.parent_table, last.id); });
  if (ids2.length) useEditor.getState().selectBlocks(ids2, ids2[0]);
  if (internal?.blocks) offerPasteAndSync(syncSources(internal), ids2);
}
