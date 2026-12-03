// Button runner (button blocks …013, database button properties /021): steps run top to bottom as
// the person who clicked. Data steps are planned with the shared planner (packages/shared/src/automation/runtime.ts)
// and committed as one undoable transaction (flushed before a confirmation step); Send notification / Send webhook
// run on the server from the stored configuration (runButtonServerSteps); Open page / Send message to agent happen
// last. Pages created by a button trigger database automations any other edit.
import type { BlockRecord, CollectionRecord } from '@nc/shared/records.ts';
import { safeHref } from '@nc/shared/url.ts';
import { newId } from '@nc/shared/ids.ts';
import {
  AutomationError, AutomationPlanner, validateSteps, type AutomationAction, type RunContext,
} from '@nc/shared/automation/index.ts';
import { api } from '../../../lib/api.ts';
import { run } from '../../../lib/blocks.ts';
import { records } from '../../../lib/store/records.ts';
import { transactions } from '../../../lib/store/transactions.ts';
import { useSession } from '../../../lib/store/session.ts';
import { useUI } from '../../../lib/store/ui.ts';
import { openPage, openPeek, pageUrl } from '../../../lib/router.ts';
import { openOverlay, PopoverSurface } from '../../../components/overlay.tsx';
import { userTimeZone } from '../advanced/context.ts';
import './automations.css';

export interface ButtonRun {
  surface: 'button_block' | 'button_property';
  steps: AutomationAction[];
  /** "This page": the clicked row (button property) or the page holding the button block */
  page?: BlockRecord;
  block?: BlockRecord;
  collectionId?: string;
  propertyId?: string;
  anchor: HTMLElement | null;
  label: string;
}

/** Resolves once every queued transaction reached the server (server steps read the saved records). */
export function afterSave(): Promise<boolean> {
  return new Promise((resolve) => {
    if (transactions.pendingCount() === 0) return resolve(true);
    const off = transactions.onSaveState((st) => {
      if (st.pending > 0) return;
      off();
      resolve(!st.error);
    });
    void transactions.flush();
  });
}

function confirmPopup(step: Extract<AutomationAction, { type: 'confirm' }>, anchor: HTMLElement | null, width = 260): Promise<boolean> {
  return new Promise((resolve) => {
    let answered = false;
    openOverlay((close) => (
      <PopoverSurface width={width}>
        <div className="nc-auto-confirm" role="alertdialog" aria-label="확인">
          <div style={{ whiteSpace: 'pre-line' }}>{step.message || '이 작업을 계속할까요?'}</div>
          <div className="nc-auto-confirm-btns">
            <button className="nc-btn primary" autoFocus onClick={() => { answered = true; close(); resolve(true); }}>{step.continue_label || '계속'}</button>
            <button className="nc-btn outline" onClick={() => { answered = true; close(); resolve(false); }}>{step.cancel_label || '취소'}</button>
          </div>
        </div>
      </PopoverSurface>
    ), { anchor: anchor ?? undefined, placement: anchor ? 'bottom-start' : 'center', offset: 6, onClose: () => { if (!answered) resolve(false); } });
  });
}

type MailPreview = { ok: boolean; message?: string; subject?: string; body?: string; to?: string[]; cc?: string[]; bcc?: string[] };
type MailEdit = { subject?: string; message?: string };

/** 메일 보내기 전 확인: "메일을 OOO님께 전송하시겠습니까?" + 참조·숨은참조(서버가 실제로 보낼 사람과 부를 이름을 알려 준다).
 *  제목·메시지는 버튼 설정이 기본값이고 여기서 이번 한 번만 고친다(재보고 등). 취소하면 null, 보내면 고친 것만 담아 돌려준다. */
async function mailConfirm(source: Record<string, unknown>, stepId: string, anchor: HTMLElement | null): Promise<MailEdit | null> {
  const pv = await api<MailPreview>('previewButtonMail', { ...source, stepId });
  if (!pv.ok) throw new AutomationError(pv.message ?? '메일 받는 사람을 확인하지 못했습니다.');
  const honor = (n: string) => (n.endsWith('님') ? n : `${n}님`);
  const question = [
    `메일을 ${(pv.to ?? []).map(honor).join(', ')}께 전송하시겠습니까?`,
    ...(pv.cc?.length ? [`참조 : ${pv.cc.join(', ')}`] : []),
    ...(pv.bcc?.length ? [`숨은참조 : ${pv.bcc.join(', ')}`] : []),
  ].join('\n');
  const orig = { subject: pv.subject ?? '', message: pv.body ?? '' };
  const cur = { ...orig };
  return new Promise((resolve) => {
    let answered = false;
    const answer = (close: () => void, ok: boolean) => {
      answered = true;
      close();
      const subject = cur.subject.trim();
      resolve(ok ? {
        subject: subject && subject !== orig.subject ? subject : undefined,
        message: cur.message !== orig.message ? cur.message : undefined,
      } : null);
    };
    openOverlay((close) => (
      <PopoverSurface width={460}>
        <div className="nc-auto-confirm" role="alertdialog" aria-label="메일 보내기 확인">
          <div style={{ whiteSpace: 'pre-line' }}>{question}</div>
          <label className="nc-auto-confirm-field">
            <span>제목</span>
            <div className="nc-input"><input defaultValue={orig.subject} onChange={(e) => { cur.subject = e.target.value; }} /></div>
          </label>
          <label className="nc-auto-confirm-field">
            <span>메시지</span>
            <div className="nc-input"><textarea rows={5} defaultValue={orig.message} placeholder="본문 위에 붙일 메시지(선택)" onChange={(e) => { cur.message = e.target.value; }} /></div>
          </label>
          <div className="nc-auto-confirm-btns">
            <button className="nc-btn primary" autoFocus onClick={() => answer(close, true)}>확인</button>
            <button className="nc-btn outline" onClick={() => answer(close, false)}>취소</button>
          </div>
        </div>
      </PopoverSurface>
    ), { anchor: anchor ?? undefined, placement: anchor ? 'bottom-start' : 'center', offset: 6, onClose: () => { if (!answered) resolve(null); } });
  });
}

function lookups(surface: ButtonRun['surface'], collectionId: string | undefined) {
  return {
    surface,
    collectionId,
    schema: records.get<CollectionRecord>('collection', collectionId)?.schema,
    collection: (id: string) => records.get<CollectionRecord>('collection', id),
    block: (id: string) => records.get<BlockRecord>('block', id),
  };
}

function rowsOf(collectionId: string): BlockRecord[] {
  return records.all<BlockRecord>('block').filter((b) => b.parent_table === 'collection' && b.parent_id === collectionId && b.alive && !b.is_template);
}

function openTarget(step: Extract<AutomationAction, { type: 'open' }>, planner: AutomationPlanner, r: ButtonRun) {
  const t = step.target;
  if (!t) return;
  if (t.type === 'url') {
    const url = safeHref(/^[a-z][a-z0-9+.-]*:/i.test(t.url) ? t.url : `https://${t.url}`);
    if (url) window.open(url, '_blank', 'noopener');
    return;
  }
  const id = t.type === 'page' ? t.page_id : t.type === 'context' ? r.page?.id : planner.stepPages.get(t.step)?.ids[0];
  if (!id) return;
  switch (step.peek ?? 'side_peek') {
    case 'center_peek': openPeek(id, 'center_peek'); break;
    case 'full_page': openPage(id); break;
    case 'new_tab': window.open(pageUrl(id), '_blank', 'noopener'); break;
    default: openPeek(id, 'side_peek');
  }
}

/** Run a button's steps. Resolves when every step finished (or the run stopped). */
export async function runButtonSteps(r: ButtonRun): Promise<void> {
  const toast = (m: string, action?: { label: string; run: () => void }) => useUI.getState().toast(m, action);
  if (!r.steps.length) {
    toast('이 버튼에는 실행할 작업이 없습니다');
    return;
  }
  const issues = validateSteps(r.steps, { type: 'button' }, lookups(r.surface, r.collectionId));
  if (issues.length) {
    toast(`버튼을 실행하지 못했습니다: ${issues[0].message}`);
    return;
  }
  // rows the "Edit pages in" steps look at (also databases this page doesn't show)
  const targets = new Set(r.steps.flatMap((s) => (s.type === 'edit_pages' && s.collection_id ? [s.collection_id] : [])));
  await Promise.all([...targets].map((cid) => api('loadCollectionRows', { collectionId: cid }).then((res) => records.mergeRecordMap(res.recordMap)).catch(() => {})));
  const me = useSession.getState().userId ?? '';
  const ctx: RunContext = {
    kind: 'button',
    getRecord: (t, id) => records.get(t as any, id),
    rowsOf,
    actorId: me,
    runAsId: me,
    page: r.page ? records.get<BlockRecord>('block', r.page.id) ?? r.page : undefined,
    now: Date.now(),
    timeZone: userTimeZone(),
    spaceId: r.page?.space_id ?? r.block?.space_id ?? useSession.getState().spaceId ?? '',
    newId,
  };
  const planner = new AutomationPlanner(ctx);
  let committed = 0;
  const flush = () => {
    const ops = planner.ops.slice(committed);
    committed = planner.ops.length;
    if (ops.length) run(r.surface === 'button_block' ? 'button.click' : 'buttonProperty.click', (tx) => { for (const op of ops) tx.apply(structuredClone(op)); });
  };
  const serverSteps: string[] = [];
  const source = r.surface === 'button_block' ? { blockId: r.block?.id } : { rowId: r.page?.id, propertyId: r.propertyId };
  let mailed = false;
  const edits: Record<string, { subject?: string; message?: string }> = {}; // 확인 창에서 이번 한 번만 고친 메일 제목·메시지
  const later: (() => void)[] = [];
  try {
    for (const step of r.steps) {
      switch (step.type) {
        case 'confirm':
          flush();
          if (!(await confirmPopup(step, r.anchor))) return;
          break;
        case 'edit_property': planner.editProperty(step); break;
        case 'add_page': planner.addPage(step); break;
        case 'edit_pages': planner.editPages(step); break;
        case 'define_variables': planner.defineVariables(step); break;
        case 'insert_blocks': if (r.block) planner.insertBlocks(step, records.get<BlockRecord>('block', r.block.id) ?? r.block); break;
        case 'mail':
          // 취소하면 아무것도 하지 않는다(앞 단계도 반영하지 않음)
          {
            const ok = await mailConfirm(source, step.id, r.anchor);
            if (!ok) return;
            if (ok.subject !== undefined || ok.message !== undefined) edits[step.id] = ok;
          }
          serverSteps.push(step.id);
          mailed = true;
          break;
        case 'notify': case 'webhook': serverSteps.push(step.id); break;
        case 'open': later.push(() => openTarget(step, planner, r)); break;
        case 'agent': later.push(() => window.dispatchEvent(new CustomEvent('nc:ask-ai', { detail: { pageId: r.page?.id, prompt: step.message } }))); break;
        default: throw new AutomationError('Slack 알림을 보내려면 인증이 필요합니다.');
      }
    }
  } catch (e) {
    flush();
    toast(e instanceof AutomationError ? `버튼을 실행하지 못했습니다: ${e.message}` : '버튼을 실행하지 못했습니다');
    return;
  }
  flush();
  if (planner.templates.length || serverSteps.length) {
    const saved = await afterSave();
    if (!saved) { toast('버튼을 실행하지 못했습니다'); return; }
  }
  for (const t of planner.templates) {
    await api<{ recordMap?: any }>('applyDatabaseTemplate', { rowId: t.rowId, templateId: t.templateId, override: true })
      .then((res) => records.mergeRecordMap(res?.recordMap))
      .catch(() => toast('페이지 추가 작업의 템플릿이 올바르지 않습니다'));
  }
  if (serverSteps.length) {
    const pages: Record<string, string[]> = {};
    for (const [k, v] of planner.stepPages) pages[k] = v.ids;
    try {
      const res = await api<{ ok: boolean; message?: string }>('runButtonServerSteps', { ...source, stepIds: serverSteps, edits, context: { pages } });
      if (!res.ok) toast(res.message ? `버튼을 실행하지 못했습니다: ${res.message}` : '버튼을 실행하지 못했습니다');
      else if (mailed) toast('전송되었습니다');
    } catch (e) {
      toast(`버튼을 실행하지 못했습니다${(e as Error)?.message ? `: ${(e as Error).message}` : ''}`);
    }
  }
  const created = planner.created.length;
  const edited = planner.edited.size;
  if (created === 1 && planner.created[0]) {
    const id = planner.created[0];
    toast('페이지 1개를 만들었습니다', { label: '열기', run: () => openPeek(id, 'side_peek') });
  } else if (created > 1) toast(`페이지 ${created}개를 만들었습니다`, { label: '실행 취소', run: () => transactions.undo() });
  else if (edited > 0 && r.surface === 'button_block' ? edited > 0 && !r.steps.some((s) => s.type === 'insert_blocks') : edited > 0) {
    toast(`페이지 ${edited}개를 편집했습니다`, { label: '실행 취소', run: () => transactions.undo() });
  }
  for (const fn of later) fn();
}
