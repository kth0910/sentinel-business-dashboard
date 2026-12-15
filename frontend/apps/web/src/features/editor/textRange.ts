// Text selection across blocks (Shift+click from a caret, dragging text out of its block), like Notion.
// The range lives in the editor store as two title offsets and is painted with the CSS Custom Highlight API. The
// start block's leaf keeps the focus with a hidden caret at the span start, so a typed character, an IME
// composition, Enter or a paste first deletes the span (flushSync: the leaf shows the joined text at once) and then
// lands at that caret through the leaf's own handling.
import { flushSync } from 'react-dom';
import { TEXT_BLOCKS } from '@nc/shared/blocks.ts';
import { addAnnotation, hasAnnotation, length, removeAnnotation, type Annotation, type RichText } from '@nc/shared/richtext.ts';
import { deleteBlocksIn, getBlock, moveBlocksIn, run, setTitle } from '../../lib/blocks.ts';
import { useEditor } from './editorState.ts';
import { titleOf } from './commands.ts';
import { offsetOf, positionAt } from './richTextDom.ts';
import { deletionPlan, joinedTitle, spanOf, spanParts, toggledTitles, type TextPoint, type TextSpan } from './textSpan.ts';

export function blockEls(root: ParentNode): HTMLElement[] {
  // database rows / cards (inside a collection view body) are records of the data source, not page blocks
  return Array.from(root.querySelectorAll<HTMLElement>('.lit-page-content .lit-selectable[data-block-id]')).filter((el) => !el.parentElement?.closest('.lit-collection-view-body'));
}

/** Selectable blocks in document order (columns are containers, not selectable). */
export function selectableIds(root: ParentNode): string[] {
  return blockEls(root)
    .map((el) => el.dataset.blockId!)
    .filter((id) => {
      const t = getBlock(id)?.type;
      return t && t !== 'column' && t !== 'column_list';
    });
}

const HIGHLIGHT = 'nc-text-range';

export function titleLeaf(root: ParentNode, id: string): HTMLElement | null {
  const el = root.querySelector<HTMLElement>(`.lit-page-content [data-content-editable-leaf="true"][data-block-id="${CSS.escape(id)}"][data-property="title"]`);
  return el && el.isContentEditable ? el : null;
}

/** Blocks a text range can start or end in: editable text blocks (code keeps its own selection). */
export function isTextEnd(root: ParentNode, id: string): boolean {
  const t = getBlock(id)?.type;
  return !!t && TEXT_BLOCKS.has(t) && t !== 'code' && !!titleLeaf(root, id);
}

const lenOf = (id: string) => length(titleOf(id));

function caretAt(x: number, y: number): { node: Node; offset: number } | null {
  const d = document as any;
  if (d.caretPositionFromPoint) {
    const p = d.caretPositionFromPoint(x, y);
    return p ? { node: p.offsetNode, offset: p.offset } : null;
  }
  const r = d.caretRangeFromPoint?.(x, y) as Range | null | undefined;
  return r ? { node: r.startContainer, offset: r.startOffset } : null;
}

/** Text offset in a leaf nearest to the pointer (above it → start, below it → end). */
export function pointInLeaf(leaf: HTMLElement, id: string, x: number, y: number): TextPoint {
  const r = leaf.getBoundingClientRect();
  const len = lenOf(id);
  if (y < r.top) return { blockId: id, offset: 0 };
  if (y > r.bottom) return { blockId: id, offset: len };
  const c = caretAt(Math.min(Math.max(x, r.left + 1), r.right - 1), Math.min(Math.max(y, r.top + 1), r.bottom - 1));
  if (c && leaf.contains(c.node)) return { blockId: id, offset: Math.min(offsetOf(leaf, c.node, c.offset), len) };
  return { blockId: id, offset: x < r.left + r.width / 2 ? 0 : len };
}

/**
 * Text point under the pointer. Over a non-text block (image, divider…) it is the nearest text block past it in the
 * direction away from `from`, so that block falls inside the range.
 */
export function pointAt(root: HTMLElement, order: string[], x: number, y: number, from: string): TextPoint | null {
  if (!order.length) return null;
  let target: string | null = null;
  let targetHasX = false;
  for (const id of order) {
    const el = root.querySelector<HTMLElement>(`.lit-selectable[data-block-id="${CSS.escape(id)}"]`);
    const r = el?.getBoundingClientRect();
    if (!r || y < r.top || y > r.bottom) continue;
    const hasX = x >= r.left && x <= r.right;
    // deepest block wins (later in document order); one under the pointer's x beats one beside it (columns)
    if (hasX || !targetHasX) {
      target = id;
      targetHasX = hasX;
    }
  }
  if (!target) {
    const first = root.querySelector(`.lit-selectable[data-block-id="${CSS.escape(order[0])}"]`)?.getBoundingClientRect();
    target = first && y < first.top ? order[0] : order[order.length - 1];
  }
  const leaf = isTextEnd(root, target) ? titleLeaf(root, target) : null;
  if (leaf) return pointInLeaf(leaf, target, x, y);
  const i = order.indexOf(target);
  const forward = i >= order.indexOf(from);
  const next = (dir: 1 | -1): TextPoint | null => {
    for (let j = i + dir; j >= 0 && j < order.length; j += dir) {
      if (isTextEnd(root, order[j])) return { blockId: order[j], offset: dir === 1 ? 0 : lenOf(order[j]) };
    }
    return null;
  };
  return forward ? next(1) ?? next(-1) : next(-1) ?? next(1);
}

export function currentSpan(order: string[]): TextSpan | null {
  const tr = useEditor.getState().textRange;
  return tr ? spanOf(order, tr.anchor, tr.focus) : null;
}

/** Start (or move) a range. A range back inside one block becomes that leaf's own text selection. */
export function setTextRange(root: HTMLElement, order: string[], anchor: TextPoint, focus: TextPoint, opts?: { hold?: boolean }) {
  if (anchor.blockId === focus.blockId) {
    clearTextRange();
    selectInLeaf(root, anchor.blockId, anchor.offset, focus.offset);
    return;
  }
  const span = spanOf(order, anchor, focus);
  if (!span) return;
  const inner = span.ids.filter((id) => !isTextEnd(root, id));
  useEditor.setState({ textRange: { anchor, focus }, textRangeBlocks: inner, selectedBlocks: [], selectionAnchor: null });
  if (opts?.hold) holdCaret(root, span.start);
}

export function clearTextRange() {
  if (useEditor.getState().textRange) useEditor.setState({ textRange: null, textRangeBlocks: [] });
}

/** Focus the start leaf with a collapsed caret at the span start (hidden by CSS while the range is on). */
export function holdCaret(root: HTMLElement, p: TextPoint) {
  const leaf = titleLeaf(root, p.blockId);
  if (!leaf) return;
  if (document.activeElement !== leaf) leaf.focus({ preventScroll: true });
  const pos = positionAt(leaf, Math.min(p.offset, lenOf(p.blockId)));
  window.getSelection()?.collapse(pos.node, pos.offset);
}

/** A text selection inside one leaf, keeping its direction (anchor → focus). */
export function selectInLeaf(root: HTMLElement, id: string, anchor: number, focus: number) {
  const leaf = titleLeaf(root, id);
  if (!leaf) return;
  if (document.activeElement !== leaf) leaf.focus({ preventScroll: true });
  const len = lenOf(id);
  const a = positionAt(leaf, Math.min(anchor, len));
  const f = positionAt(leaf, Math.min(focus, len));
  window.getSelection()?.setBaseAndExtent(a.node, a.offset, f.node, f.offset);
}

export function paintTextRange(root: HTMLElement | null, span: TextSpan | null) {
  const registry = (CSS as any).highlights as Map<string, unknown> | undefined;
  const Highlight = (window as any).Highlight;
  if (!registry || !Highlight) return;
  if (!root || !span) {
    registry.delete(HIGHLIGHT);
    return;
  }
  const ranges: Range[] = [];
  for (const p of spanParts(span, lenOf, (id) => isTextEnd(root, id))) {
    const leaf = titleLeaf(root, p.id);
    if (!leaf) continue;
    const s = positionAt(leaf, p.start);
    const e = positionAt(leaf, p.end);
    const r = document.createRange();
    try {
      r.setStart(s.node, s.offset);
      r.setEnd(e.node, e.offset);
      ranges.push(r);
    } catch {
      /* leaf re-rendering: the next paint catches up */
    }
  }
  registry.set(HIGHLIGHT, new Highlight(...ranges));
}

/** Delete the span: the start block keeps its text before the span plus the end block's text after it. */
export function deleteTextSpan(span: TextSpan) {
  const { start, end } = span;
  const same = start.blockId === end.blockId;
  const startTitle = titleOf(start.blockId);
  const endTitle = titleOf(end.blockId);
  const at = { blockId: start.blockId, offset: start.offset };
  run('Text.deleteAcrossBlocks', (tx) => {
    setTitle(tx, start.blockId, joinedTitle(startTitle, start.offset, endTitle, end.offset, same));
    if (same) return;
    const plan = deletionPlan(
      span.ids,
      (id) => {
        const b = getBlock(id);
        return b?.parent_table === 'block' ? b.parent_id : undefined;
      },
      (id) => getBlock(id)?.content ?? [],
    );
    const after = plan.after ? getBlock(plan.after) : undefined;
    if (plan.rescue.length && after) moveBlocksIn(tx, plan.rescue, { parentId: after.parent_id, parentTable: after.parent_table as any, after: after.id });
    deleteBlocksIn(tx, plan.remove);
  }, { selectionBefore: at, selectionAfter: at });
  clearTextRange();
}

/** Typing, IME, Enter or paste over the range: delete it now and leave the caret where the input lands. */
export function deleteForInput(root: HTMLElement, span: TextSpan) {
  flushSync(() => deleteTextSpan(span));
  holdCaret(root, span.start);
}

/** ⌘B/I/U/E… over the range: removed when all of it has the mark, otherwise added. */
export function toggleTextSpanMark(root: ParentNode, span: TextSpan, ann: Annotation) {
  const next = toggledTitles(spanParts(span, lenOf, (id) => isTextEnd(root, id)), titleOf, ann);
  if (!next.size) return;
  run('textAnnotationActions.annotateSelection', (tx) => {
    for (const [id, t] of next) setTitle(tx, id, t);
  });
}

/** Text parts of the span as single-leaf ranges (title property), in document order. */
export function spanTextRanges(root: ParentNode, span: TextSpan): { blockId: string; property: string; start: number; end: number }[] {
  return spanParts(span, lenOf, (id) => isTextEnd(root, id)).map((p) => ({ blockId: p.id, property: 'title', start: p.start, end: p.end }));
}

/** Every selected part has the mark (pressed state of B / I / U … in the range menu). */
export function spanHasMark(root: ParentNode, span: TextSpan, key: Annotation[0]): boolean {
  const parts = spanTextRanges(root, span);
  return parts.length > 0 && parts.every((p) => hasAnnotation(titleOf(p.blockId), p.start, p.end, key));
}

function editSpanTitles(root: ParentNode, span: TextSpan, action: string, edit: (t: RichText, start: number, end: number) => RichText) {
  const parts = spanTextRanges(root, span);
  if (!parts.length) return;
  run(action, (tx) => {
    for (const p of parts) setTitle(tx, p.blockId, edit(titleOf(p.blockId), p.start, p.end));
  });
}

/** Clear format over the range: bold, italic, underline, strike, code and colors (links and mentions stay). */
export function clearTextSpanFormat(root: ParentNode, span: TextSpan) {
  editSpanTitles(root, span, 'textAnnotationActions.clearFormat', (t, s, e) => {
    for (const k of ['b', 'i', '_', 's', 'c', 'h'] as const) t = removeAnnotation(t, s, e, k);
    return t;
  });
}

export function setTextSpanColor(root: ParentNode, span: TextSpan, color: string) {
  editSpanTitles(root, span, 'textAnnotationActions.annotateSelection', (t, s, e) => addAnnotation(t, s, e, ['h', color]));
}
