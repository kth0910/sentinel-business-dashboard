// The text action card for a text selection across blocks (textRange.ts): what applies to every selected line at
// once — turn the blocks into another type, text/background color, bold, italic, underline, clear format, strike,
// code. Links, comments, equations and AI stay with single-block selections (TextActionMenu).
import { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { TEXT_BLOCKS } from '@nc/shared/blocks.ts';
import type { Annotation } from '@nc/shared/richtext.ts';
import { Icon } from '../../../components/Icon.tsx';
import { openMenu } from '../../../components/Menu.tsx';
import { getBlock } from '../../../lib/blocks.ts';
import { records } from '../../../lib/store/records.ts';
import { colorToken } from '../../../lib/colorToken.ts';
import { useEditor } from '../editorState.ts';
import { rectsForRange } from '../richTextDom.ts';
import { suggestingIn } from '../../comments/suggestEdits.ts';
import { spanOf } from '../textSpan.ts';
import { clearTextSpanFormat, isTextEnd, selectableIds, setTextRange, setTextSpanColor, spanHasMark, spanTextRanges, titleLeaf, toggleTextSpanMark } from '../textRange.ts';
import { colorsOf, valueOf } from './format.ts';
import { openColorMenu } from './ColorMenu.tsx';
import { blockTypeLabel, turnIntoItems } from './turnInto.ts';
import { TBtn, tok, turnIntoIcon, useTextMenu } from './TextActionMenu.tsx';

const mod = 'Ctrl+';

export function TextRangeMenu({ readOnly }: { readOnly: boolean }) {
  const tr = useEditor((s) => s.textRange);
  const mouseDown = useTextMenu((s) => s.mouseDown);
  const [popup, setPopup] = useState<string | null>(null);
  const [, setTick] = useState(0);
  // follow scrolling, and show the new pressed states after an edit
  useEffect(() => {
    if (!tr) return;
    const bump = () => setTick((t) => t + 1);
    window.addEventListener('scroll', bump, true);
    window.addEventListener('resize', bump);
    const unsub = records.subscribeAll(bump);
    return () => {
      window.removeEventListener('scroll', bump, true);
      window.removeEventListener('resize', bump);
      unsub();
    };
  }, [tr]);

  if (!tr || readOnly || mouseDown) return null;
  const span = spanOf(selectableIds(document), tr.anchor, tr.focus);
  const endLeaf = span && titleLeaf(document, span.end.blockId);
  const startLeaf = span && titleLeaf(document, span.start.blockId);
  if (!span || !endLeaf || !startLeaf) return null;
  const root = startLeaf.closest<HTMLElement>('.nc-editor-surface');
  const parts = spanTextRanges(document, span);
  const textIds = span.ids.filter((id) => isTextEnd(document, id));
  const locked = span.ids.some((id) => suggestingIn(id));
  const has = (k: Annotation[0]) => spanHasMark(document, span, k);
  const colors = parts.length ? colorsOf(valueOf(parts[0].blockId), parts[0].start, parts[0].end) : {};
  const first = getBlock(textIds[0]);
  const sameType = textIds.every((id) => getBlock(id)?.type === first?.type && !!getBlock(id)?.format?.toggleable === !!first?.format?.toggleable);

  // anchored at the end of the range like the single-block card: 16px right of / below its last line
  const endRects = rectsForRange(endLeaf, 0, span.end.offset).filter((r) => r.width > 0 || r.height > 0);
  const lr = endLeaf.getBoundingClientRect();
  const x = endRects.length ? endRects[endRects.length - 1].right : lr.left;
  const y = endRects.length ? endRects[endRects.length - 1].bottom : lr.top + Math.min(lr.height, 24);
  const cardW = 192;
  const cardH = 132;
  let left = x;
  let top = y;
  if (top + 16 + cardH > window.innerHeight - 8) top = Math.max(-8, startLeaf.getBoundingClientRect().top - cardH - 32);
  if (left + 16 + cardW > window.innerWidth - 8) left = window.innerWidth - 8 - cardW - 16;

  const edit = (fn: () => void) => {
    if (!locked) fn();
  };
  const mark = (ann: Annotation) => edit(() => toggleTextSpanMark(document, span, ann));
  const openTurnInto = (el: HTMLElement) => {
    if (popup) return;
    setPopup('turnInto');
    // block types whose title stays the block's own text (not code, callouts that nest it, pages, columns)
    const items = turnIntoItems().filter((t) => TEXT_BLOCKS.has(t.type) && t.type !== 'code' && t.type !== 'callout' && !t.pickParent && !t.columns);
    openMenu(el, {
      width: 220,
      maxHeight: '70vh',
      sections: [{
        items: items.map((t) => ({
          label: t.label,
          icon: t.icon,
          checked: sameType && first?.type === t.type && !!first?.format?.toggleable === !!t.format?.toggleable,
          onSelect: () => edit(() => {
            t.apply(textIds);
            // the leaves re-mount under the new block type: the start leaf takes the hidden caret again
            if (root) setTimeout(() => setTextRange(root, selectableIds(root), tr.anchor, tr.focus, { hold: true }));
          }),
        })),
      }],
    }, { placement: 'right-start', offset: 6, onClose: () => setPopup(null) });
  };

  const content = (
    <div className="lit-text-action-menu" style={{ position: 'fixed', top, left, zIndex: 998, pointerEvents: 'none' }}>
      <div style={{ pointerEvents: 'none', padding: 16 }}>
        <div className="nc-tam-card" data-testid="text-range-menu" onMouseDown={(e) => e.preventDefault()}>
          <div role="button" tabIndex={0} aria-haspopup="dialog" className="nc-tam-turninto" data-tooltip="선택한 줄을 모두 바꾸기" data-tooltip-side="right" onClick={(e) => openTurnInto(e.currentTarget)}>
            <div className="nc-tam-turninto-icon"><Icon name={sameType && first ? turnIntoIcon(first.type, !!first.format?.toggleable) : 'textNormal'} size={20} /></div>
            <div className="nc-tam-turninto-label">{sameType && first ? blockTypeLabel(first.type, !!first.format?.toggleable) : '여러 형식'}</div>
            <Icon name="arrowChevronSingleRightSmall" size={16} style={{ color: 'var(--lp-icon-secondary)' }} />
          </div>
          <div className="nc-tam-divider" />
          <div className="nc-tam-rows">
            <div className="nc-tam-row">
              <TBtn
                haspopup
                expanded={popup === 'color'}
                tip="텍스트 색"
                onPress={(el) => {
                  if (!parts.length) return;
                  setPopup('color');
                  openColorMenu(el, parts[0], () => setPopup(null), (c) => edit(() => setTextSpanColor(document, span, c)));
                }}
              >
                <div
                  className="nc-tam-color-a"
                  style={{
                    color: colors.text ? `var(${colorToken(tok(colors.text), 'text-secondary')})` : 'var(--lp-text-primary)',
                    background: colors.bg ? `var(${colorToken(tok(colors.bg), 'bg-secondary')})` : undefined,
                    boxShadow: `inset 0 0 0 1px var(${colorToken(tok(colors.bg ?? colors.text ?? 'gray'), 'border-primary-transparent')})`,
                  }}
                >
                  A
                </div>
              </TBtn>
              <TBtn icon="textBold" tip="굵게" sub={`${mod}B`} pressed={has('b')} onPress={() => mark(['b'])} />
              <TBtn icon="textItalic" tip="기울임꼴" sub={`${mod}I`} pressed={has('i')} onPress={() => mark(['i'])} />
              <TBtn icon="textUnderline" tip="밑줄" sub={`${mod}U`} pressed={has('_')} onPress={() => mark(['_'])} />
              <TBtn icon="textX" width={28} tip="서식 지우기" label="서식 지우기" onPress={() => edit(() => clearTextSpanFormat(document, span))} />
            </div>
            <div className="nc-tam-row">
              <TBtn icon="textStrikethrough" tip="취소선" sub={`${mod}Shift+X`} pressed={has('s')} onPress={() => mark(['s'])} />
              <TBtn icon="code" tip="코드 서식" sub={`${mod}E`} pressed={has('c')} onPress={() => mark(['c'])} />
            </div>
          </div>
        </div>
      </div>
    </div>
  );
  return createPortal(content, document.body);
}
