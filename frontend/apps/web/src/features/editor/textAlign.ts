// Text alignment (⋮⋮ › 정렬) for text, headings and quotes: format.block_text_align ('center' | 'right'; left = unset).
import type { BlockRecord } from '@nc/shared/records.ts';

export const TEXT_ALIGN_BLOCKS = new Set(['text', 'header', 'sub_header', 'sub_sub_header', 'header_4', 'quote']);

export type TextAlign = 'left' | 'center' | 'right';

export function textAlignOf(b: BlockRecord | undefined): TextAlign {
  const a = (b?.format as { block_text_align?: unknown } | undefined)?.block_text_align;
  return b && TEXT_ALIGN_BLOCKS.has(b.type) && (a === 'center' || a === 'right') ? a : 'left';
}
