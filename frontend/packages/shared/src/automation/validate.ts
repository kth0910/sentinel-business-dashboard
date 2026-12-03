// Configuration checks shown while editing: the builder marks the failing
// step and keeps "Enable" / "Save" disabled; the server re-validates before saving and before running.
// Messages are en-US.
import type { BlockRecord, CollectionRecord, PropertySchema } from '../records.ts';
import { parse } from '../formula/parser.ts';
import { branchTypes, inferSource, type FormulaType, type TypeEnv } from '../formula/typecheck.ts';
import { recurrenceValid } from './recurrence.ts';
import { EDITABLE_PROPERTY_TYPES, LIMITS, TRIGGER_PROPERTY_TYPES, type AutomationAction, type AutomationTrigger, type PropertyEdit, type ValueRef } from './types.ts';

export interface ValidationIssue {
  stepId?: string;
  trigger?: boolean;
  message: string;
  /** longer hint shown in the step tooltip ("error tips") */
  tip?: string;
}

export interface ValidationLookups {
  surface: 'automation' | 'button_block' | 'button_property';
  /** schema of the data source the automation / button property belongs to */
  schema?: Record<string, PropertySchema>;
  collection(id: string): CollectionRecord | undefined;
  block(id: string): BlockRecord | undefined;
  webhooksAllowed?: boolean;
  /** the data source of the trigger page / clicked row: types `Trigger page.Property` in formulas */
  collectionId?: string;
}

export function validUrl(raw: string): boolean {
  try {
    const u = new URL(raw.trim());
    return (u.protocol === 'http:' || u.protocol === 'https:') && !!u.hostname;
  } catch {
    return false;
  }
}

const HEADER_NAME = /^[!#$%&'*+.^_`|~0-9A-Za-z-]{1,100}$/;
const FORBIDDEN_HEADERS = new Set(['host', 'content-length', 'connection', 'transfer-encoding', 'cookie', 'content-type']);

function formulaProblem(src: string): string | null {
  if (!src.trim()) return '수식이 값을 반환해야 합니다';
  if (src.length > LIMITS.formulaLength) return '수식을 해석할 수 없습니다';
  return parse(src).error ? '수식을 해석할 수 없습니다' : null;
}

/** Context keys a formula references ({{lit:context:…}} tokens: page, actor, step:<id>, var:<step>:<var> …). */
export function formulaContextKeys(src: string): string[] {
  const out: string[] = [];
  for (const m of src.matchAll(/\{\{lit:context:([^}]*)\}\}/g)) {
    try {
      out.push(decodeURIComponent(m[1]));
    } catch {
      out.push(m[1]);
    }
  }
  return out;
}

/** Formula types known while validating: outputs of earlier steps and their variables. */
interface TypeState {
  env: TypeEnv;
  steps: Map<string, FormulaType>;
  vars: Map<string, FormulaType>;
}

function typeState(look: ValidationLookups): TypeState {
  const st: TypeState = { env: { schema: look.schema ?? {} }, steps: new Map(), vars: new Map() };
  st.env = {
    schema: look.schema ?? {},
    collectionId: look.collectionId,
    getCollection: (id) => look.collection(id),
    contextType: (k) => {
      switch (k) {
        case 'page': return look.surface === 'button_block' ? undefined : ({ type: 'block', collection: look.collectionId } as FormulaType);
        case 'actor': case 'page_creator': return { type: 'person' };
        case 'now': case 'today': return { type: 'date' };
        default: break;
      }
      if (k.startsWith('step:')) return st.steps.get(k.slice(5));
      if (k.startsWith('var:')) return st.vars.get(k.slice(4));
      return undefined;
    },
  };
  return st;
}

/** Do the step / variable tokens of a formula point at earlier steps (never at the step being defined)? */
function contextRefsProblem(src: string, stepIds: Set<string>, st: TypeState | undefined): string | null {
  for (const k of formulaContextKeys(src)) {
    if (k.startsWith('step:') && !stepIds.has(k.slice(5))) return '참조한 변수를 사용할 수 없습니다';
    if (k.startsWith('var:')) {
      const [stepId] = k.slice(4).split(':');
      if (!stepIds.has(stepId) || (st && !st.vars.has(k.slice(4)))) return '참조한 변수를 사용할 수 없습니다';
    }
  }
  return null;
}

const known = (t: FormulaType | undefined): t is FormulaType => !!t && t.type !== 'unknown' && t.type !== 'expression';

/** Can a formula of type `t` fill a property of type `propType`? (unknown / empty() always pass) */
export function formulaFitsProperty(propType: string, t: FormulaType): boolean {
  if (!known(t) || t.type === 'undefined') return true;
  const el = t.type === 'array' ? (t.of as FormulaType | undefined) : undefined;
  const one = (x: string) => t.type === x;
  const oneOrList = (x: string) => one(x) || (t.type === 'array' && (!known(el) || el.type === 'undefined' || el.type === x));
  switch (propType) {
    case 'title': case 'text': return true;
    case 'url': case 'email': case 'phone_number': return one('text') || one('number');
    case 'file': return oneOrList('text');
    case 'number': return one('number');
    case 'checkbox': return one('checkbox');
    case 'date': return one('date');
    case 'select': case 'status': return one('text');
    case 'multi_select': return oneOrList('text');
    case 'person': return oneOrList('person');
    case 'relation': return oneOrList('block');
    default: return true;
  }
}

/** Type problems of a formula: "수식에 유형 오류가 있습니다" when its type can't fill the target
 *  property, "수식이 값을 반환해야 합니다" when the branches of a condition disagree (`""` for empty). */
function formulaTypeProblem(src: string, st: TypeState | undefined, propType?: string): string | null {
  if (!st) return null;
  let t: FormulaType;
  try {
    t = inferSource(src, st.env);
  } catch {
    return null;
  }
  if (t.type === 'unknown') {
    const branches = branchTypes(src, st.env)?.filter((b) => b.type !== 'undefined');
    if (branches && branches.length > 1 && branches.every(known) && new Set(branches.map((b) => JSON.stringify(b.type === 'array' ? { type: 'array', of: (b.of as FormulaType)?.type } : { type: b.type }))).size > 1) return '수식이 값을 반환해야 합니다';
    return null;
  }
  if (propType && !formulaFitsProperty(propType, t)) return '수식에 유형 오류가 있습니다';
  return null;
}

function refsProblem(refs: ValueRef[] | undefined, stepIds: Set<string>, st?: TypeState, propType?: string): string | null {
  for (const r of refs ?? []) {
    if (r.type === 'formula') {
      const p = formulaProblem(r.formula) ?? contextRefsProblem(r.formula, stepIds, st)
        // a formula that is the whole value of a typed property must return that type
        ?? formulaTypeProblem(r.formula, st, refs!.length === 1 ? propType : undefined);
      if (p) return p;
    }
    if ((r.type === 'step' || r.type === 'variable') && !stepIds.has(r.step)) return '참조한 변수를 사용할 수 없습니다';
    if (r.type === 'variable' && st && !st.vars.has(`${r.step}:${r.variable}`)) return '참조한 변수를 사용할 수 없습니다';
  }
  return null;
}

function editsProblems(edits: PropertyEdit[], schema: Record<string, PropertySchema> | undefined, stepIds: Set<string>, st?: TypeState): string | null {
  if (!edits.length) return '속성을 추가하거나 이 단계를 삭제하세요';
  for (const e of edits) {
    const prop = schema?.[e.property];
    if (!prop) return '속성이 더 이상 없습니다';
    if (!EDITABLE_PROPERTY_TYPES.has(prop.type)) return '이 속성 유형은 여기에서 쓸 수 없습니다';
    const needsValue = e.op === 'add' || e.op === 'remove' || (e.op === 'set' && !['title', 'text', 'url', 'email', 'phone_number', 'checkbox'].includes(prop.type));
    if (needsValue && !e.values.length) return '속성을 추가하거나 이 단계를 삭제하세요';
    const p = refsProblem(e.values, stepIds, st, prop.type);
    if (p) return p;
  }
  return null;
}

export function validateTrigger(trigger: AutomationTrigger, schema: Record<string, PropertySchema> | undefined): ValidationIssue[] {
  const out: ValidationIssue[] = [];
  if (trigger.type === 'event') {
    if (!trigger.events.length) out.push({ trigger: true, message: '트리거를 추가하세요' });
    for (const ev of trigger.events) {
      if (ev.type !== 'property_edited') continue;
      const prop = schema?.[ev.property];
      if (!prop) out.push({ trigger: true, message: '속성이 더 이상 없습니다', tip: '이 자동화를 켜려면 오류를 고치거나 이 단계를 삭제하세요' });
      else if (!TRIGGER_PROPERTY_TYPES.has(prop.type)) out.push({ trigger: true, message: '이 속성 유형은 여기에서 쓸 수 없습니다' });
    }
  } else if (trigger.type === 'recurrence' && !recurrenceValid(trigger.recurrence)) {
    out.push({ trigger: true, message: '필수 항목이 비어 있습니다' });
  }
  return out;
}

/** Issues of the steps (in order); `surface` decides which actions are allowed. */
export function validateSteps(actions: AutomationAction[], trigger: AutomationTrigger, look: ValidationLookups): ValidationIssue[] {
  const out: ValidationIssue[] = [];
  const seen = new Set<string>();
  const st = typeState(look);
  let webhooks = 0;
  if (!actions.length && look.surface !== 'automation') out.push({ message: '이 버튼에 동작이 없습니다' });
  if (actions.length > LIMITS.steps) out.push({ message: '단계가 너무 많습니다' });
  for (const a of actions) {
    const issue = (message: string, tip?: string) => out.push({ stepId: a.id, message, tip });
    switch (a.type) {
      case 'edit_property': {
        if (trigger.type === 'recurrence') issue('대상을 선택하세요', '속성 편집은 반복 트리거와 함께 쓸 수 없습니다');
        const p = editsProblems(a.edits, look.schema, seen, st);
        if (p) issue(p, '이 자동화를 켜려면 오류를 고치거나 이 단계를 삭제하세요');
        if (look.collectionId) st.steps.set(a.id, { type: 'block', collection: look.collectionId } as FormulaType);
        break;
      }
      case 'add_page': {
        if (!a.collection_id) { issue('새 페이지를 만들 데이터베이스를 선택하세요', '이 자동화를 켜려면 대상을 추가하거나 이 단계를 삭제하세요'); break; }
        const col = look.collection(a.collection_id);
        if (!col) { issue('데이터베이스를 찾을 수 없습니다', '이 자동화를 켜려면 대상을 바꾸거나 이 단계를 삭제하세요'); break; }
        const host = look.block(col.parent_id);
        if (col.alive === false || host?.alive === false) { issue('데이터베이스가 휴지통에 있습니다', '이 자동화를 켜려면 대상을 복원하거나 이 단계를 삭제하세요'); break; }
        if (a.template_id) {
          const tpl = look.block(a.template_id);
          if (!tpl || tpl.alive === false) issue('선택한 템플릿이 휴지통에 있습니다', '이 자동화를 켜려면 템플릿을 복원하거나 새 템플릿을 선택하거나 이 단계를 삭제하세요');
          else if (!(col.template_pages ?? []).includes(a.template_id)) issue('페이지 템플릿이 올바르지 않습니다');
        }
        if (a.edits.length) {
          const p = editsProblems(a.edits, col.schema, seen, st);
          if (p) issue(p);
        }
        st.steps.set(a.id, { type: 'block', collection: col.id } as FormulaType);
        break;
      }
      case 'edit_pages': {
        if (a.source) {
          if (!seen.has(a.source.step)) issue('참조한 변수를 사용할 수 없습니다');
          if (!a.edits.length) issue('속성을 추가하거나 이 단계를 삭제하세요');
          const src = st.steps.get(a.source.step);
          if (src) st.steps.set(a.id, src.type === 'array' ? src : ({ type: 'array', of: src } as FormulaType));
          break;
        }
        if (!a.collection_id) { issue('이 단계의 데이터베이스를 선택하세요', '이 자동화를 켜려면 대상을 추가하거나 이 단계를 삭제하세요'); break; }
        const col = look.collection(a.collection_id);
        if (!col) { issue('데이터베이스를 찾을 수 없습니다', '이 자동화를 켜려면 대상을 바꾸거나 이 단계를 삭제하세요'); break; }
        if (col.alive === false || look.block(col.parent_id)?.alive === false) { issue('데이터베이스가 휴지통에 있습니다', '이 자동화를 켜려면 대상을 복원하거나 이 단계를 삭제하세요'); break; }
        for (const f of a.filter?.filters ?? []) {
          const leaf = f as { property?: string };
          if (leaf.property && !col.schema[leaf.property]) { issue('필터에 삭제된 속성이 있습니다'); break; }
        }
        const p = editsProblems(a.edits, col.schema, seen, st);
        if (p) issue(p);
        st.steps.set(a.id, { type: 'array', of: { type: 'block', collection: col.id } } as FormulaType);
        break;
      }
      case 'notify':
      case 'mail': {
        if (a.type === 'mail' && look.surface === 'automation') { issue('메일은 버튼에서만 보낼 수 있습니다', '이 단계를 삭제하세요'); break; }
        if (a.type === 'mail' && !a.subject.length) issue('메일 제목을 추가하세요', '버튼을 쓰려면 제목을 추가하거나 이 단계를 삭제하세요');
        if (a.target.type === 'users') {
          if (!a.target.user_ids.length && !(a.target.dynamic?.length)) issue('받는 사람을 한 명 이상 선택하세요', '이 자동화를 켜려면 받는 사람을 추가하거나 이 단계를 삭제하세요');
          if (a.target.user_ids.length > LIMITS.notifyUsers) issue('받는 사람을 한 명 이상 선택하세요', `최대 ${LIMITS.notifyUsers}명까지 선택하세요`);
        } else if (!look.schema?.[a.target.property] || look.schema[a.target.property].type !== 'person') {
          issue('대상 속성이 없습니다', '다른 대상 속성을 선택하거나 이 단계를 삭제하세요');
        }
        if (a.type === 'mail' && [a.cc, a.bcc].some((x) => (x?.user_ids.length ?? 0) > LIMITS.notifyUsers)) issue('참조할 사람이 너무 많습니다', `최대 ${LIMITS.notifyUsers}명까지 선택하세요`);
        if (a.type === 'notify' && !a.message.length) issue('알림 메시지를 추가하세요', '이 자동화를 켜려면 메시지를 추가하거나 이 단계를 삭제하세요');
        const p = refsProblem(a.message, seen, st) ?? (a.type === 'mail' ? refsProblem(a.subject, seen, st) : null);
        if (p) issue(p);
        break;
      }
      case 'webhook': {
        webhooks++;
        if (look.webhooksAllowed === false) issue('이 워크스페이스에서 사용할 수 없습니다', '이 설정을 바꾸려면 워크스페이스 관리자에게 문의하세요.');
        if (!validUrl(a.url)) issue('올바른 URL을 입력하세요');
        if (a.headers.length > LIMITS.customHeaders) issue('사용자 지정 헤더가 너무 많습니다');
        else if (a.headers.some((h) => !HEADER_NAME.test(h.key) || FORBIDDEN_HEADERS.has(h.key.toLowerCase()) || /[\r\n]/.test(h.value) || h.value.length > 1000)) issue('사용자 지정 헤더 필드가 올바르지 않습니다');
        if (webhooks > LIMITS.webhookActions) issue(`자동화에는 웹훅 동작을 최대 ${LIMITS.webhookActions}개까지 둘 수 있습니다`);
        break;
      }
      case 'define_variables': {
        if (!a.variables.length) issue('수식이 값을 반환해야 합니다');
        for (const v of a.variables) {
          const p = formulaProblem(v.formula);
          if (p) { issue(p); break; }
          // variables of one action can't reference each other (this step isn't "seen" yet)
          const r = contextRefsProblem(v.formula, seen, st) ?? formulaTypeProblem(v.formula, st);
          if (r) { issue(r, r === '참조한 변수를 사용할 수 없습니다' ? '다른 변수가 사용하는 변수는 별도의 동작에서 정의하세요' : undefined); break; }
        }
        for (const v of a.variables) {
          let t: FormulaType = { type: 'unknown' };
          try { t = inferSource(v.formula, st.env); } catch { /* unknown */ }
          st.vars.set(`${a.id}:${v.id}`, t);
        }
        break;
      }
      case 'open':
        if (!a.target || (a.target.type === 'url' && !validUrl(a.target.url)) || (a.target.type === 'page' && !a.target.page_id)) issue('페이지, 양식, 링크 열기의 대상이 없습니다');
        else if (a.target.type === 'step' && !seen.has(a.target.step)) issue('참조한 변수를 사용할 수 없습니다');
        else if (a.target.type === 'page' && look.block(a.target.page_id)?.alive === false) issue('선택한 블록이 휴지통에 있습니다');
        break;
      case 'confirm':
        break;
      case 'insert_blocks':
        if (look.surface !== 'button_block') issue('지원하지 않는 설정입니다');
        break;
      case 'agent':
        if (!a.message.trim()) issue('저장하기 전에 메시지를 수정하세요');
        break;
      case 'slack':
        issue('이 단계를 쓰려면 먼저 Slack을 연결하세요');
        break;
    }
    seen.add(a.id);
  }
  return out;
}

export function validateAutomation(trigger: AutomationTrigger, actions: AutomationAction[], look: ValidationLookups): ValidationIssue[] {
  return [...(look.surface === 'automation' ? validateTrigger(trigger, look.schema) : []), ...validateSteps(actions, trigger, look)];
}
