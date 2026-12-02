// Custom formulas in automation and button fields: the formula editor in automation
// mode — "From this automation" values (Trigger page / This page, Whoever triggered / clicked, Page creator,
// Time triggered, Date triggered, pages of earlier steps, variables) as {{lit:context:…}} tokens, trigger-page
// properties as member paths (Trigger page.Status), with a page of the data source.
import type { BlockRecord, CollectionRecord } from '@nc/shared/records.ts';
import { contextLabel, type ValueRef } from '@nc/shared/automation/index.ts';
import { dateFromMs, datetimeFromMs, encodeToken, type FValue } from '@nc/shared/formula/index.ts';
import { records } from '../../../lib/store/records.ts';
import { useSession } from '../../../lib/store/session.ts';
import { openCustomFormulaEditor, type CustomFormula } from '../advanced/FormulaEditor.tsx';
import { userTimeZone } from '../advanced/context.ts';
import { contextKeys, ctxSurface, earlierOutputs, refLabel, type EditorCtx } from './valueRefs.tsx';

const DESCRIPTIONS: Record<string, [string, string]> = {
  page: ['편집되어 이 워크플로를 실행시킨 항목입니다.', '이 버튼이 들어 있는 항목입니다.'],
  actor: ['편집해서 이 워크플로를 실행시킨 사용자입니다.', '이 버튼을 클릭한 사람입니다.'],
  page_creator: ['이 워크플로를 실행시킨 항목을 만든 사용자입니다.', '이 페이지를 만든 사용자입니다.'],
  now: ['이 워크플로가 실행을 시작한 시간입니다.', '이 버튼을 클릭한 시간입니다.'],
  today: ['이 워크플로가 실행을 시작한 날짜입니다.', '이 버튼을 클릭한 날짜입니다.'],
};

function refKey(r: ValueRef): string | null {
  if (r.type === 'step') return `step:${r.step}`;
  if (r.type === 'variable') return `var:${r.step}:${r.variable}`;
  return null;
}

export function customFormulaFor(c: EditorCtx, onSave: (src: string) => void): CustomFormula {
  const surface = ctxSurface(c);
  const items: CustomFormula['contextItems'] = contextKeys(c).map((k) => ({
    key: k,
    label: contextLabel(k, surface),
    icon: k === 'page' ? 'page' : k === 'actor' || k === 'page_creator' ? 'person' : k === 'now' ? 'clock' : 'date',
    description: DESCRIPTIONS[k][surface === 'automation' ? 0 : 1],
    type: k === 'page' ? 'block' : k === 'actor' || k === 'page_creator' ? 'person' : 'date',
  }));
  const out = earlierOutputs(c);
  for (const r of out.pages) {
    const key = refKey(r)!;
    const step = c.steps.find((s) => s.id === (r as { step: string }).step);
    items.push({ key, label: refLabel(r, c).label, icon: 'page', description: step?.type === 'edit_pages' ? '이 단계에서 편집한 페이지입니다.' : '항목 추가 작업으로 만든 항목입니다.', type: step?.type === 'edit_pages' ? 'list' : 'block' });
  }
  for (const r of out.variables) items.push({ key: refKey(r)!, label: refLabel(r, c).label, icon: 'formula', description: '이 자동화의 앞 단계에서 정의한 변수입니다.' });
  const col = records.get<CollectionRecord>('collection', c.collectionId);
  const me = useSession.getState().userId ?? '';
  return {
    title: '수식 편집',
    collectionId: c.collectionId,
    blockId: c.blockId,
    contextItems: items,
    contextLabel: (k) => (k === 'page' ? contextLabel('page', surface) : items.find((i) => i.key === k)?.label),
    contextValue: (k, row): FValue | undefined => {
      const now = Date.now();
      const tz = userTimeZone();
      switch (k) {
        case 'page': return row ? { type: 'block', value: { table: 'block', id: row.id, spaceId: row.space_id } } : undefined;
        case 'actor': return { type: 'person', value: { table: 'lit_user', id: me } };
        case 'page_creator': return row?.created_by_id ? { type: 'person', value: { table: 'lit_user', id: row.created_by_id } } : undefined;
        case 'now': return { type: 'date', value: datetimeFromMs(now, tz) };
        case 'today': return { type: 'date', value: dateFromMs(now, tz) };
        default: return undefined;
      }
    },
    propertyInsert: col ? (propId) => `${encodeToken({ type: 'context', key: 'page' })}.${encodeToken({ type: 'block_property', property: propId, collection: { id: col.id, table: 'collection', spaceId: col.space_id as string | undefined } })}` : undefined,
    onSave,
  };
}

export function openAutomationFormula(anchor: HTMLElement | null, opts: { c: EditorCtx; initial: string; onSave: (src: string) => void; row?: BlockRecord }) {
  return openCustomFormulaEditor(anchor, { ...customFormulaFor(opts.c, opts.onSave), initial: opts.initial, rowId: opts.row?.id });
}
