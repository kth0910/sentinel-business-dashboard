// Labels of the automation builder and the summary card caption ("상태: 완료 시, 작업의 페이지 편집").
import type { PropertySchema } from '../records.ts';
import { frequencyText } from './recurrence.ts';
import type { ActionType, AutomationAction, AutomationTrigger, ConditionOp, ContextKey, PropertyCondition, TriggerEvent } from './types.ts';

export interface ActionMeta {
  type: ActionType;
  /** menu label ("Add a page to…") */
  label: string;
  /** step card title without the trailing ellipsis */
  title: string;
  icon: string;
  description: string;
}

export const ACTION_META: Record<ActionType, ActionMeta> = {
  edit_property: { type: 'edit_property', label: '속성 편집…', title: '속성 편집', icon: 'sliders', description: '이 페이지의 속성을 바꿉니다.' },
  insert_blocks: { type: 'insert_blocks', label: '블록 추가', title: '블록 추가', icon: 'duplicate', description: '이 페이지에 텍스트나 블록을 추가합니다.' },
  add_page: { type: 'add_page', label: '페이지 추가…', title: '페이지 추가', icon: 'plus', description: '데이터베이스에 페이지를 만듭니다.' },
  edit_pages: { type: 'edit_pages', label: '페이지 편집…', title: '페이지 편집', icon: 'pencilLine', description: '선택한 데이터베이스 페이지의 속성을 바꿉니다.' },
  notify: { type: 'notify', label: '알림 보내기…', title: '알림 보내기', icon: 'bell', description: '워크스페이스의 한 명 이상에게 알림을 보냅니다.' },
  mail: { type: 'mail', label: '이메일 보내기…', title: '이메일 보내기', icon: 'gmail', description: '워크스페이스의 한 명 이상에게 이메일을 보냅니다.' },
  webhook: { type: 'webhook', label: '웹훅 보내기', title: '웹훅 보내기', icon: 'curlyBraces', description: '사용자 지정 URL로 요청을 보냅니다.' },
  confirm: { type: 'confirm', label: '확인 요청', title: '확인 요청', icon: 'questionMarkCircle', description: '계속하기 전에 확인을 요청합니다.' },
  open: { type: 'open', label: '페이지, 양식, 링크 열기', title: '열기', icon: 'arrowDiagonalUpRight', description: '선택한 페이지, 양식, 링크를 엽니다.' },
  agent: { type: 'agent', label: '에이전트에게 메시지 보내기', title: '에이전트에게 메시지 보내기', icon: 'chatBubble', description: '내 메시지로 에이전트 대화를 시작합니다.' },
  slack: { type: 'slack', label: 'Slack으로 알림…', title: 'Slack으로 알림', icon: 'slack', description: '사람이나 채널에 Slack 메시지를 보냅니다.' },
  define_variables: { type: 'define_variables', label: '변수 설정', title: '변수 설정', icon: 'equalSquare', description: '이후 단계에서 다시 쓸 값을 만듭니다.' },
};

/** Action menu order per surface. */
export const ACTION_ORDER: Record<'automation' | 'button_block' | 'button_property', ActionType[]> = {
  automation: ['edit_property', 'add_page', 'edit_pages', 'notify', 'mail', 'webhook', 'slack', 'define_variables'],
  button_property: ['edit_property', 'add_page', 'edit_pages', 'notify', 'mail', 'webhook', 'confirm', 'open', 'agent', 'slack', 'define_variables'],
  button_block: ['insert_blocks', 'add_page', 'edit_pages', 'notify', 'mail', 'webhook', 'confirm', 'open', 'agent', 'slack', 'define_variables'],
};

/** Labels of context values ("@" values), per surface. */
export function contextLabel(key: ContextKey, surface: 'automation' | 'button'): string {
  switch (key) {
    case 'page': return surface === 'automation' ? '트리거된 페이지' : '이 페이지';
    case 'actor': return surface === 'automation' ? '트리거한 사람' : '클릭한 사람';
    case 'page_creator': return '페이지 생성자';
    case 'now': return '트리거된 시각';
    case 'today': return '트리거된 날짜';
  }
}

export const CONDITION_LABELS: Record<ConditionOp, string> = {
  edited: '편집됨',
  cleared: '비워짐',
  is: '일치',
  is_not: '일치하지 않음',
  contains: '포함',
  does_not_contain: '제외',
  starts_with: '다음으로 시작',
  ends_with: '다음으로 끝남',
  equals: '=',
  not_equals: '≠',
  greater_than: '>',
  less_than: '<',
  greater_than_or_equal_to: '≥',
  less_than_or_equal_to: '≤',
};

export interface NameLookups {
  user?(id: string): string;
  page?(id: string): string;
  collection?(id: string): string;
}

function quoteValues(prop: PropertySchema | undefined, cond: PropertyCondition, names: NameLookups): string {
  const vals = cond.values ?? [];
  if (prop?.type === 'checkbox') return vals[0] === 'unchecked' ? '체크 해제됨' : '체크됨';
  const shown = vals.map((v) => (prop?.type === 'person' ? names.user?.(v) || '알 수 없음' : prop?.type === 'relation' ? names.page?.(v) || '제목 없음' : v));
  return shown.join(', ');
}

/** "상태: 완료", "태그에 버그 포함", "완료: 체크됨", "추정치 > 3", "담당자 변경". */
export function conditionText(prop: PropertySchema | undefined, cond: PropertyCondition, names: NameLookups = {}): string {
  const name = prop?.name ?? '삭제된 속성';
  if (!prop) return '삭제된 속성 변경';
  const vals = cond.values ?? [];
  if (cond.op === 'edited' || ((cond.op === 'is' || cond.op === 'contains') && !vals.length && prop.type !== 'checkbox')) return `${name} 변경`;
  if (cond.op === 'cleared') return `${name} 비움`;
  if (prop.type === 'checkbox') return `${name}: ${quoteValues(prop, cond, names)}`;
  const v = quoteValues(prop, cond, names);
  if ((prop.type === 'person' || prop.type === 'relation') && cond.op === 'contains') return vals.length > 1 ? `${name}에 ${v} 중 하나 포함` : `${name}에 ${v} 포함`;
  if ((prop.type === 'person' || prop.type === 'relation') && cond.op === 'does_not_contain') return vals.length > 1 ? `${name}에 ${v} 모두 없음` : `${name}에 ${v} 없음`;
  switch (cond.op) {
    case 'is': return `${name}: ${v}`;
    case 'is_not': return `${name}: ${v} 아님`;
    case 'contains': return `${name}에 ${v} 포함`;
    case 'does_not_contain': return `${name}에 ${v} 미포함`;
    case 'starts_with': return `${name}이(가) ${v}(으)로 시작`;
    case 'ends_with': return `${name}이(가) ${v}(으)로 끝남`;
    default: return `${name} ${CONDITION_LABELS[cond.op]} ${v}`;
  }
}

export function triggerEventText(ev: TriggerEvent, schema: Record<string, PropertySchema>, names: NameLookups = {}): string {
  switch (ev.type) {
    case 'page_added': return '페이지 추가';
    case 'any_property_edited': return '아무 속성 변경';
    case 'property_edited': return conditionText(schema[ev.property], ev.condition, names);
  }
}

function lowerFirst(s: string) {
  return s ? s[0].toLowerCase() + s.slice(1) : s;
}

export function triggerText(trigger: AutomationTrigger, schema: Record<string, PropertySchema>, names: NameLookups = {}): string {
  if (trigger.type === 'button') return '버튼 클릭';
  if (trigger.type === 'recurrence') return frequencyText(trigger.recurrence);
  // event names read in lower case inside the sentence ("When page added, …"); property names keep their case
  const parts = trigger.events.map((e) => (e.type === 'property_edited' ? triggerEventText(e, schema, names) : lowerFirst(triggerEventText(e, schema, names))));
  return parts.join(trigger.mode === 'all' ? ' 그리고 ' : ' 또는 ');
}

/** Short summary of one action ("작업의 페이지 편집", "2명에게 알림"). */
export function actionText(a: AutomationAction, ctx: { collectionId?: string; schema?: Record<string, PropertySchema> } & NameLookups = {}): string {
  switch (a.type) {
    case 'edit_property': {
      const names = a.edits.map((e) => ctx.schema?.[e.property]?.name).filter(Boolean);
      return names.length ? `${names.join(', ')} 편집` : '속성 편집';
    }
    case 'add_page': return a.collection_id && a.collection_id === ctx.collectionId ? '여기에 페이지 만들기' : '다른 곳에 페이지 만들기';
    case 'edit_pages':
      if (a.source) return '페이지 편집';
      return a.collection_id && a.collection_id === ctx.collectionId ? '여기의 페이지 편집' : `${(a.collection_id && ctx.collection?.(a.collection_id)) || '다른 데이터베이스'}의 페이지 편집`;
    case 'notify': {
      if (a.target.type === 'property') return `${ctx.schema?.[a.target.property]?.name ?? '속성'}에 알림`;
      const n = a.target.user_ids.length + (a.target.dynamic?.length ?? 0);
      if (n === 1 && a.target.user_ids[0]) return `${ctx.user?.(a.target.user_ids[0]) || '1명'}에게 알림`;
      return `${n}명에게 알림`;
    }
    case 'webhook': return '웹훅으로 전송';
    case 'define_variables': return `사용자 지정 변수 ${a.variables.length}개 정의`;
    case 'confirm': return '확인 표시';
    case 'open': return '페이지 열기';
    case 'insert_blocks': return '블록 삽입';
    case 'agent': return '에이전트에게 메시지 보내기';
    case 'mail': return '이메일 보내기';
    case 'slack': return 'Slack 메시지 보내기';
  }
}

/** Summary card caption: "{triggers} 시, {actions}" / "{frequency}, {actions}". */
export function automationCaption(trigger: AutomationTrigger, actions: AutomationAction[], ctx: { collectionId?: string; schema: Record<string, PropertySchema> } & NameLookups): string {
  const acts = actions.map((a) => actionText(a, ctx));
  const list = acts.length <= 1 ? acts.join('') : `${acts.slice(0, -1).join(', ')}, ${acts[acts.length - 1]}`;
  if (trigger.type === 'recurrence') return `${frequencyText(trigger.recurrence)}, ${list || '…'}`;
  return `${triggerText(trigger, ctx.schema, ctx) || '…'} 시, ${list || '…'}`;
}

/** Default automation name: "{creatorName}의 자동화". */
export function defaultAutomationName(creatorName: string | undefined): string {
  return creatorName ? `${creatorName}의 자동화` : '자동화';
}
