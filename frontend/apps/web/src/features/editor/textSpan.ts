// Model side of a text selection across blocks: which part of which block title it covers, what deleting it does
// to the block tree, and toggling a mark over it. Pure (no DOM, no store) so it can be tested on its own.
import { addAnnotation, concat, deleteRange, hasAnnotation, removeAnnotation, slice, type Annotation, type RichText } from '@nc/shared/richtext.ts';

export interface TextPoint {
  blockId: string;
  offset: number;
}

/** The two points in document order, with every block from the start block to the end block (inclusive). */
export interface TextSpan {
  start: TextPoint;
  end: TextPoint;
  ids: string[];
}

export function spanOf(order: string[], a: TextPoint, b: TextPoint): TextSpan | null {
  const i = order.indexOf(a.blockId);
  const j = order.indexOf(b.blockId);
  if (i < 0 || j < 0) return null;
  const forward = i < j || (i === j && a.offset <= b.offset);
  return forward ? { start: a, end: b, ids: order.slice(i, j + 1) } : { start: b, end: a, ids: order.slice(j, i + 1) };
}

/** [start, end) of each text block's title inside the span; empty parts are left out. */
export function spanParts(span: TextSpan, lenOf: (id: string) => number, isText: (id: string) => boolean): { id: string; start: number; end: number }[] {
  const out: { id: string; start: number; end: number }[] = [];
  for (const id of span.ids) {
    if (!isText(id)) continue;
    const len = lenOf(id);
    const s = id === span.start.blockId ? Math.min(span.start.offset, len) : 0;
    const e = id === span.end.blockId ? Math.min(span.end.offset, len) : len;
    if (s < e) out.push({ id, start: s, end: e });
  }
  return out;
}

/** Title of the start block after the span is deleted: its text before the span + the end block's text after it. */
export function joinedTitle(startTitle: RichText, startOffset: number, endTitle: RichText, endOffset: number, sameBlock: boolean): RichText {
  if (sameBlock) return deleteRange(startTitle, startOffset, endOffset);
  return concat(slice(startTitle, 0, startOffset), slice(endTitle, endOffset));
}

/**
 * Blocks removed when the span is deleted (every block after the start block up to the end block, top-most only:
 * their children go with them), and the children that must survive: those of the end block and of its removed
 * ancestors that come after the span. They move to follow the top-most removed ancestor (`after`), deepest first.
 */
export function deletionPlan(ids: string[], parentOf: (id: string) => string | undefined, childrenOf: (id: string) => string[]): { remove: string[]; rescue: string[]; after: string | null } {
  const covered = new Set(ids.slice(1));
  if (!covered.size) return { remove: [], rescue: [], after: null };
  const coveredAncestor = (id: string) => {
    for (let p = parentOf(id), i = 0; p && i < 50; p = parentOf(p), i++) if (covered.has(p)) return true;
    return false;
  };
  const remove = ids.slice(1).filter((id) => !coveredAncestor(id));
  const chain: string[] = [];
  for (let id: string | undefined = ids[ids.length - 1]; id && covered.has(id); id = parentOf(id)) chain.push(id);
  const rescue = chain.flatMap((id) => childrenOf(id).filter((k) => !covered.has(k)));
  return { remove, rescue, after: chain[chain.length - 1] ?? null };
}

/** New titles after toggling `ann` over the parts: removed when every part already has it, otherwise added. */
export function toggledTitles(parts: { id: string; start: number; end: number }[], titleOf: (id: string) => RichText, ann: Annotation): Map<string, RichText> {
  const has = parts.length > 0 && parts.every((p) => hasAnnotation(titleOf(p.id), p.start, p.end, ann[0]));
  const out = new Map<string, RichText>();
  for (const p of parts) {
    const t = titleOf(p.id);
    out.set(p.id, has ? removeAnnotation(t, p.start, p.end, ann[0]) : addAnnotation(t, p.start, p.end, ann));
  }
  return out;
}
