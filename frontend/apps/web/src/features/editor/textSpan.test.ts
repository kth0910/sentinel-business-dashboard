import { describe, expect, it } from 'vitest';
import { toPlainText, type RichText } from '@nc/shared/richtext.ts';
import { deletionPlan, joinedTitle, spanOf, spanParts, toggledTitles } from './textSpan.ts';

const order = ['a', 'b', 'c', 'd'];

describe('spanOf', () => {
  it('orders the points by document order, whichever end is the anchor', () => {
    const fwd = spanOf(order, { blockId: 'b', offset: 2 }, { blockId: 'd', offset: 1 });
    const back = spanOf(order, { blockId: 'd', offset: 1 }, { blockId: 'b', offset: 2 });
    expect(fwd).toEqual({ start: { blockId: 'b', offset: 2 }, end: { blockId: 'd', offset: 1 }, ids: ['b', 'c', 'd'] });
    expect(back).toEqual(fwd);
    expect(spanOf(order, { blockId: 'x', offset: 0 }, { blockId: 'a', offset: 0 })).toBeNull();
  });
});

describe('spanParts', () => {
  it('cuts the first and last block, takes middle text blocks whole and skips non-text blocks', () => {
    const span = spanOf(order, { blockId: 'a', offset: 3 }, { blockId: 'd', offset: 2 })!;
    const parts = spanParts(span, () => 5, (id) => id !== 'c');
    expect(parts).toEqual([
      { id: 'a', start: 3, end: 5 },
      { id: 'b', start: 0, end: 5 },
      { id: 'd', start: 0, end: 2 },
    ]);
  });
});

describe('joinedTitle', () => {
  it('keeps the text before the start and after the end, with their marks', () => {
    const start: RichText = [['Hello ', [['b']]], ['world']];
    const end: RichText = [['foo '], ['bar', [['i']]]];
    const t = joinedTitle(start, 6, end, 4, false);
    expect(toPlainText(t)).toBe('Hello bar');
    expect(t).toEqual([['Hello ', [['b']]], ['bar', [['i']]]]);
    expect(toPlainText(joinedTitle([['abcdef']], 1, [], 0, true))).toBe('abcdef');
    expect(toPlainText(joinedTitle([['abcdef']], 1, [['abcdef']], 4, true))).toBe('aef');
  });
});

describe('deletionPlan', () => {
  // page: a, m(toggle: b(children: b1), c), d   — document order a, m, b, b1, c, d
  const parent: Record<string, string | undefined> = { a: undefined, m: undefined, b: 'm', b1: 'b', c: 'm', d: undefined };
  const kids: Record<string, string[]> = { m: ['b', 'c'], b: ['b1'] };
  const parentOf = (id: string) => parent[id];
  const childrenOf = (id: string) => kids[id] ?? [];

  it('removes the covered blocks top-most and keeps the children after the range, deepest first', () => {
    expect(deletionPlan(['a', 'm', 'b'], parentOf, childrenOf)).toEqual({ remove: ['m'], rescue: ['b1', 'c'], after: 'm' });
  });
  it('deletes a middle block with its children', () => {
    expect(deletionPlan(['a', 'm', 'b', 'b1', 'c', 'd'], parentOf, childrenOf)).toEqual({ remove: ['m', 'd'], rescue: [], after: 'd' });
  });
  it('keeps children of the end block when the start block is its parent', () => {
    expect(deletionPlan(['m', 'b'], parentOf, childrenOf)).toEqual({ remove: ['b'], rescue: ['b1'], after: 'b' });
  });
  it('does nothing within one block', () => {
    expect(deletionPlan(['a'], parentOf, childrenOf)).toEqual({ remove: [], rescue: [], after: null });
  });
});

describe('toggledTitles', () => {
  const titles: Record<string, RichText> = { a: [['abc', [['b']]]], b: [['xyz']] };
  it('adds the mark unless every part has it, then removes it', () => {
    const parts = [{ id: 'a', start: 1, end: 3 }, { id: 'b', start: 0, end: 2 }];
    const added = toggledTitles(parts, (id) => titles[id], ['b']);
    expect(added.get('b')).toEqual([['xy', [['b']]], ['z']]);
    const removed = toggledTitles(parts, (id) => added.get(id) ?? titles[id], ['b']);
    expect(removed.get('a')).toEqual([['a', [['b']]], ['bc']]);
    expect(removed.get('b')).toEqual([['xyz']]);
  });
});
