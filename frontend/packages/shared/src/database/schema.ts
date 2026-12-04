// Property-type / view-type metadata: creatable order, picker sections, number/date/time formats,
// status defaults, filter operator sets, aggregations by type, filter labels, relative dates,
// aggregation labels, group-by defaults, peek modes and load limits.
import type { PropertySchema, PropertyType, SelectOption } from '../records.ts';
import type { GroupBy, StatusGroup } from './types.ts';

export interface PropertyTypeMeta {
  type: PropertyType | 'last_visited_time';
  label: string;
  /** icon name for <Icon> (icon registry name where known) */
  icon: string;
  description?: string;
  tooltip?: string;
  section?: 'basic' | 'advanced' | 'metadata';
  /** order in "Change type"/creatable list */
  creatableOrder?: number;
  filterValueType: FilterValueType | null;
  aggregations: string[];
  /** group-by default config */
  groupable: boolean;
  /** value is computed, not stored in block.properties */
  computed?: boolean;
  /** cell has no popup editor (toggle / read only) */
  noEditor?: boolean;
}

export type FilterValueType =
  | 'text' | 'number' | 'checkbox' | 'select' | 'multi_select' | 'status' | 'person' | 'relation' | 'date' | 'file'
  | 'location' | 'verification' | 'place' | 'formula' | 'rollup';

export const FILTER_OPERATORS: Record<FilterValueType, string[]> = {
  text: ['string_is', 'string_is_not', 'string_contains', 'string_does_not_contain', 'string_starts_with', 'string_ends_with', 'is_empty', 'is_not_empty'],
  number: ['number_equals', 'number_does_not_equal', 'number_greater_than', 'number_less_than', 'number_greater_than_or_equal_to', 'number_less_than_or_equal_to', 'is_empty', 'is_not_empty'],
  checkbox: ['checkbox_is', 'checkbox_is_not'],
  select: ['enum_is', 'enum_is_not', 'is_empty', 'is_not_empty'],
  multi_select: ['enum_contains', 'enum_does_not_contain', 'is_empty', 'is_not_empty'],
  status: ['status_is', 'status_is_not', 'is_empty', 'is_not_empty'],
  person: ['person_contains', 'person_does_not_contain', 'is_empty', 'is_not_empty'],
  relation: ['relation_contains', 'relation_does_not_contain', 'is_empty', 'is_not_empty'],
  date: ['date_is', 'date_is_before', 'date_is_after', 'date_is_on_or_before', 'date_is_on_or_after', 'date_is_within', 'date_is_relative_to', 'is_empty', 'is_not_empty'],
  file: ['is_empty', 'is_not_empty'],
  location: ['location_is', 'location_is_not'],
  verification: ['verification_is', 'verification_is_not'],
  // place name / address text
  place: ['string_contains', 'string_does_not_contain', 'is_empty', 'is_not_empty'],
  formula: [],
  rollup: [],
};

/** Menu labels (en-US) */
export const FILTER_OPERATOR_LABELS: Record<string, string> = {
  string_is: '일치', string_is_not: '일치하지 않음', string_contains: '포함', string_does_not_contain: '제외',
  string_starts_with: '다음으로 시작', string_ends_with: '다음으로 끝남', is_empty: '비어 있음', is_not_empty: '값이 있음',
  checkbox_is: '일치', checkbox_is_not: '일치하지 않음', enum_is: '일치', enum_is_not: '일치하지 않음', enum_contains: '포함',
  enum_does_not_contain: '제외', status_is: '일치', status_is_not: '일치하지 않음', person_contains: '포함',
  person_does_not_contain: '제외', relation_contains: '포함', relation_does_not_contain: '제외',
  location_is: '일치', location_is_not: '일치하지 않음', number_equals: '=', number_does_not_equal: '≠', number_greater_than: '>',
  number_less_than: '<', number_greater_than_or_equal_to: '≥', number_less_than_or_equal_to: '≤', date_is: '일치',
  date_is_before: '이전', date_is_after: '이후', date_is_on_or_before: '당일 또는 이전', date_is_on_or_after: '당일 또는 이후',
  date_is_within: '기간 내', date_is_relative_to: '오늘 기준', verification_is: '일치', verification_is_not: '일치하지 않음',
  any: '하나라도', none: '없음', every: '모두',
};

/** Chip labels; others reuse the menu label. */
export const FILTER_CHIP_LABELS: Record<string, string> = {
  string_is_not: '아님', checkbox_is_not: '아님', enum_is_not: '아님', status_is_not: '아님', location_is_not: '아님', verification_is_not: '아님',
  date_is_before: '이전', date_is_after: '이후', date_is_on_or_before: '당일 또는 이전', date_is_on_or_after: '당일 또는 이후',
};

export const RELATIVE_DATE_VALUES = ['today', 'tomorrow', 'yesterday', 'one_week_ago', 'one_week_from_now', 'one_month_ago', 'one_month_from_now'] as const;
export const RELATIVE_DATE_LABELS: Record<string, string> = {
  today: '오늘', tomorrow: '내일', yesterday: '어제', one_week_ago: '1주 전', one_week_from_now: '1주 후',
  one_month_ago: '1개월 전', one_month_from_now: '1개월 후', exact: '정확한 날짜',
  this_week: '이번 주', the_past_week: '지난 1주', the_past_month: '지난 1개월', the_past_year: '지난 1년',
  the_next_week: '다음 1주', the_next_month: '다음 1개월', the_next_year: '다음 1년', custom: '상대 기간', surrounding: '앞뒤 기간',
  // relation filters on a Sprints database
  current_sprint: '현재', next_sprint: '다음', last_sprint: '지난',
};

/** Range presets for "Is within" / "Relative to today". */
export const RELATIVE_RANGE_PRESETS: Record<string, { type: 'relative'; value: string; unit: 'day' | 'week' | 'month' | 'year'; direction?: 'past' | 'future'; count?: number }> = {
  this_week: { type: 'relative', value: 'surrounding', unit: 'week' },
  the_past_week: { type: 'relative', value: 'custom', direction: 'past', count: 1, unit: 'week' },
  the_past_month: { type: 'relative', value: 'custom', direction: 'past', count: 1, unit: 'month' },
  the_past_year: { type: 'relative', value: 'custom', direction: 'past', count: 1, unit: 'year' },
  the_next_week: { type: 'relative', value: 'custom', direction: 'future', count: 1, unit: 'week' },
  the_next_month: { type: 'relative', value: 'custom', direction: 'future', count: 1, unit: 'month' },
  the_next_year: { type: 'relative', value: 'custom', direction: 'future', count: 1, unit: 'year' },
};

const AGG_TEXT = ['count', 'count_values', 'unique', 'empty', 'not_empty', 'percent_empty', 'percent_not_empty'];
const AGG_NUMBER = [...AGG_TEXT, 'sum', 'average', 'median', 'min', 'max', 'range'];
const AGG_DATE = [...AGG_TEXT, 'earliest_date', 'latest_date', 'date_range'];
const AGG_CHECKBOX = ['count', 'checked', 'unchecked', 'percent_checked', 'percent_unchecked'];

export const PROPERTY_TYPES: PropertyTypeMeta[] = [
  { type: 'title', label: '제목', icon: 'font', filterValueType: 'text', aggregations: AGG_TEXT, groupable: true, tooltip: '데이터베이스 항목의 이름입니다. 페이지 제목이 됩니다.' },
  { type: 'text', label: '텍스트', icon: 'propText', section: 'basic', creatableOrder: 0, filterValueType: 'text', aggregations: AGG_TEXT, groupable: true, description: '한 줄짜리 짧은 텍스트입니다.', tooltip: '메모, 요약, 설명에 쓰는 서식 있는 텍스트입니다.' },
  { type: 'number', label: '숫자', icon: 'propNumber', section: 'basic', creatableOrder: 1, filterValueType: 'number', aggregations: AGG_NUMBER, groupable: true, description: '통화, 퍼센트 등 여러 형식을 쓸 수 있는 숫자 값입니다.', tooltip: '개수, 가격, 진행률 같은 수치를 저장합니다.' },
  { type: 'select', label: '선택', icon: 'propSelect', section: 'basic', creatableOrder: 2, filterValueType: 'select', aggregations: AGG_TEXT, groupable: true, description: '옵션 중 하나를 고릅니다.', tooltip: '태그 하나로 항목을 분류합니다.' },
  { type: 'multi_select', label: '다중 선택', icon: 'propMultiSelect', section: 'basic', creatableOrder: 3, filterValueType: 'multi_select', aggregations: AGG_TEXT, groupable: true, description: '목록에서 옵션을 하나 이상 고릅니다.', tooltip: '여러 태그로 항목을 여러 분류에 넣습니다.' },
  { type: 'status', label: '상태', icon: 'burst', section: 'basic', creatableOrder: 4, filterValueType: 'status', aggregations: [...AGG_TEXT, 'count_per_group', 'percent_per_group'], groupable: true, description: '상태 옵션을 단계별로 묶습니다', tooltip: '할 일, 진행 중, 완료 같은 단계로 진행 상황을 추적합니다.' },
  { type: 'date', label: '날짜', icon: 'propDate', section: 'basic', creatableOrder: 5, filterValueType: 'date', aggregations: AGG_DATE, groupable: true, description: '날짜나 기간이며 시간도 넣을 수 있습니다.', tooltip: '캘린더나 타임라인 보기에서 날짜와 마감일을 씁니다.' },
  { type: 'person', label: '사람', icon: 'propPerson', section: 'basic', creatableOrder: 6, filterValueType: 'person', aggregations: AGG_TEXT, groupable: true, description: '팀원을 이 항목에 연결합니다.', tooltip: '워크스페이스 멤버를 언급해 일을 맡기거나 논의합니다.' },
  { type: 'file', label: '파일과 미디어', icon: 'files', section: 'basic', creatableOrder: 7, filterValueType: 'file', aggregations: AGG_TEXT, groupable: false, description: '파일이나 이미지를 첨부합니다.', tooltip: '문서와 이미지를 항목에 함께 두고 빠르게 엽니다.' },
  { type: 'checkbox', label: '체크박스', icon: 'propCheckbox', section: 'basic', creatableOrder: 8, filterValueType: 'checkbox', aggregations: AGG_CHECKBOX, groupable: true, noEditor: true, description: '예/아니요 상태를 표시합니다.', tooltip: '체크박스로 간단히 할 일을 관리합니다.' },
  { type: 'url', label: 'URL', icon: 'propUrl', section: 'basic', creatableOrder: 9, filterValueType: 'text', aggregations: AGG_TEXT, groupable: true, description: '웹 주소를 저장합니다.', tooltip: '저장한 주소를 새 탭에서 엽니다.' },
  { type: 'email', label: '이메일', icon: 'propEmail', section: 'basic', creatableOrder: 10, filterValueType: 'text', aggregations: AGG_TEXT, groupable: true, description: '이메일 주소를 저장합니다.', tooltip: '메일 앱에서 주소를 엽니다.' },
  { type: 'phone_number', label: '전화번호', icon: 'propPhone', section: 'basic', creatableOrder: 11, filterValueType: 'text', aggregations: AGG_TEXT, groupable: true, description: '전화번호를 저장합니다.', tooltip: '번호를 선택하면 전화를 겁니다.' },
  { type: 'formula', label: '수식', icon: 'formula', section: 'advanced', creatableOrder: 12, filterValueType: 'formula', aggregations: AGG_NUMBER, groupable: true, computed: true, noEditor: true, description: '항목의 다른 속성으로 값을 계산합니다.', tooltip: 'Sentinel Workspace 수식으로 다른 속성 값을 계산합니다.' },
  { type: 'relation', label: '관계형', icon: 'propRelation', section: 'advanced', creatableOrder: 13, filterValueType: 'relation', aggregations: AGG_TEXT, groupable: true, description: '다른 데이터베이스의 페이지와 항목을 연결합니다.', tooltip: '여러 데이터베이스의 관련 항목을 연결합니다.' },
  { type: 'rollup', label: '롤업', icon: 'propRollup', section: 'advanced', creatableOrder: 14, filterValueType: 'rollup', aggregations: AGG_NUMBER, groupable: true, computed: true, noEditor: true, description: '연결된 페이지의 값을 요약합니다.', tooltip: '관련 항목의 필드를 모아 계산합니다.' },
  { type: 'created_time', label: '생성 일시', icon: 'createdTime', section: 'metadata', creatableOrder: 15, filterValueType: 'date', aggregations: AGG_DATE, groupable: true, computed: true, noEditor: true, description: '항목을 만든 시각을 보여 줍니다.', tooltip: '생성 일시는 자동으로 기록됩니다.' },
  { type: 'created_by', label: '생성자', icon: 'createdBy', section: 'metadata', creatableOrder: 16, filterValueType: 'person', aggregations: AGG_TEXT, groupable: true, computed: true, noEditor: true, description: '항목을 만든 사람을 보여 줍니다.', tooltip: '생성자는 자동으로 기록됩니다.' },
  { type: 'last_edited_time', label: '최종 편집 일시', icon: 'editedTime', section: 'metadata', creatableOrder: 17, filterValueType: 'date', aggregations: AGG_DATE, groupable: true, computed: true, noEditor: true, description: '항목이 마지막으로 바뀐 시각을 보여 줍니다.', tooltip: '최종 편집 일시는 자동으로 갱신됩니다.' },
  { type: 'last_edited_by', label: '최종 편집자', icon: 'editedBy', section: 'metadata', creatableOrder: 18, filterValueType: 'person', aggregations: AGG_TEXT, groupable: true, computed: true, noEditor: true, description: '항목을 마지막으로 바꾼 사람을 보여 줍니다.', tooltip: '최종 편집자는 자동으로 기록됩니다.' },
  { type: 'button', label: '버튼', icon: 'cursorButton', section: 'advanced', creatableOrder: 19, filterValueType: null, aggregations: [], groupable: false, noEditor: true, description: '설정한 동작을 실행하는 버튼입니다.', tooltip: '이 항목의 속성으로 동작을 실행합니다.' },
  { type: 'location', label: '위치', icon: 'viewTable', creatableOrder: 20, filterValueType: 'location', aggregations: ['count', 'count_values', 'unique'], groupable: true, computed: true, noEditor: true, description: '위치입니다.', tooltip: '이 항목이 들어 있는 데이터베이스를 보여 줍니다.' },
  { type: 'verification', label: '확인', icon: 'verification', creatableOrder: 21, filterValueType: 'verification', aggregations: [], groupable: false, description: '확인 상태입니다.', tooltip: '소유자 확인과 선택적인 만료일을 보여 줍니다.' },
  { type: 'place', label: '장소', icon: 'location', section: 'advanced', creatableOrder: 22, filterValueType: 'place', aggregations: AGG_TEXT, groupable: false, description: '실제 장소입니다.', tooltip: '지도에 장소를 보여 줍니다.' },
  { type: 'auto_increment_id', label: 'ID', icon: 'numero', section: 'advanced', creatableOrder: 23, filterValueType: 'number', aggregations: AGG_NUMBER, groupable: false, computed: true, noEditor: true, description: '항목마다 하나씩 늘어나는 번호입니다.', tooltip: '고칠 수 없는 고유 숫자 ID를 만듭니다.' },
  { type: 'last_visited_time', label: '최근 방문', icon: 'clock', filterValueType: 'date', aggregations: AGG_DATE, groupable: true, computed: true, noEditor: true },
];

const META_BY_TYPE = new Map(PROPERTY_TYPES.map((m) => [m.type, m]));

export function propertyTypeMeta(type: string | undefined): PropertyTypeMeta {
  return META_BY_TYPE.get((type ?? 'text') as PropertyType) ?? META_BY_TYPE.get('text')!;
}

/** "+ Add property" grid sections: basic 12, advanced 6, metadata 4. */
export const PICKER_SECTIONS: { id: 'basic' | 'advanced' | 'metadata'; types: PropertyType[] }[] = [
  { id: 'basic', types: ['text', 'number', 'select', 'multi_select', 'status', 'date', 'person', 'file', 'checkbox', 'url', 'phone_number', 'email'] },
  { id: 'advanced', types: ['relation', 'rollup', 'formula', 'button', 'auto_increment_id', 'place'] },
  { id: 'metadata', types: ['created_time', 'last_edited_time', 'created_by', 'last_edited_by'] },
];

/** Change-type submenu order (creatable order). */
export const CREATABLE_TYPES: PropertyType[] = [
  'text', 'number', 'select', 'multi_select', 'status', 'date', 'person', 'file', 'checkbox', 'url', 'email', 'phone_number',
  'formula', 'relation', 'rollup', 'created_time', 'created_by', 'last_edited_time', 'last_edited_by', 'button', 'place', 'auto_increment_id',
];

export function filterOperatorsFor(prop: PropertySchema | undefined, resultType?: string): string[] {
  if (!prop) return [];
  const meta = propertyTypeMeta(prop.type);
  let vt = meta.filterValueType;
  if (vt === 'formula' || vt === 'rollup') vt = (computedFilterType(resultType) ?? 'text') as FilterValueType;
  return vt ? FILTER_OPERATORS[vt] : [];
}

function computedFilterType(resultType?: string): FilterValueType | null {
  switch (resultType) {
    case 'number': return 'number';
    case 'checkbox': case 'boolean': return 'checkbox';
    case 'date': return 'date';
    case 'person': return 'person';
    case 'block': case 'relation': return 'relation';
    case 'text': case 'string': return 'text';
    default: return resultType ? 'text' : null;
  }
}

export function defaultFilterOperator(prop: PropertySchema | undefined): string {
  const ops = filterOperatorsFor(prop, (prop as any)?.formula2?.result_type?.type);
  if (!prop) return 'string_contains';
  switch (propertyTypeMeta(prop.type).filterValueType) {
    case 'text': return 'string_contains';
    case 'multi_select': return 'enum_contains';
    case 'select': return 'enum_is';
    case 'status': return 'status_is';
    case 'person': return 'person_contains';
    case 'relation': return 'relation_contains';
    case 'number': return 'number_equals';
    case 'checkbox': return 'checkbox_is';
    case 'date': return 'date_is';
    default: return ops[0] ?? 'is_not_empty';
  }
}

// ---------- calculations ---------

export const AGGREGATION_LABELS: Record<string, { full: string; short: string; description?: string }> = {
  none: { full: '없음', short: '계산' },
  count: { full: '모두 세기', short: '개수', description: '빈 페이지를 포함해 모든 페이지를 셉니다.' },
  count_values: { full: '값 세기', short: '값', description: '채워진 값을 셉니다. 여러 값을 가진 필드는 선택된 값마다 셉니다.' },
  unique: { full: '고유 값 세기', short: '고유 값', description: '데이터베이스 전체에서 서로 다른 값을 셉니다.' },
  show_unique: { full: '고유 값 목록', short: '고유 값 표시', description: '데이터베이스에 있는 서로 다른 값을 나열합니다.' },
  empty: { full: '빈 값 세기', short: '빈 값', description: '이 필드가 비어 있는 항목을 셉니다.' },
  not_empty: { full: '값 있는 항목 세기', short: '값 있음', description: '이 필드에 값이 있는 항목을 셉니다.' },
  percent_empty: { full: '빈 값 비율', short: '빈 값', description: '필드가 비어 있는 항목의 비율을 보여 줍니다.' },
  percent_not_empty: { full: '값 있는 항목 비율', short: '값 있음', description: '필드에 값이 있는 항목의 비율을 보여 줍니다.' },
  checked: { full: '체크됨', short: '체크됨', description: '체크된 상자를 셉니다.' },
  unchecked: { full: '체크 해제됨', short: '체크 해제됨', description: '체크 해제된 상자를 셉니다.' },
  percent_checked: { full: '체크된 비율', short: '체크됨', description: '체크된 상자의 비율을 보여 줍니다.' },
  percent_unchecked: { full: '체크 해제된 비율', short: '체크 해제됨', description: '체크 해제된 상자의 비율을 보여 줍니다.' },
  sum: { full: '합계', short: '합계', description: '숫자 값을 더합니다.' },
  average: { full: '평균', short: '평균', description: '숫자 값의 평균을 계산합니다.' },
  median: { full: '중앙값', short: '중앙값', description: '숫자 값의 가운데 값을 찾습니다.' },
  min: { full: '최솟값', short: '최솟값', description: '가장 작은 숫자 값을 찾습니다.' },
  max: { full: '최댓값', short: '최댓값', description: '가장 큰 숫자 값을 찾습니다.' },
  range: { full: '범위', short: '범위', description: '최솟값부터 최댓값까지의 차이를 계산합니다.' },
  earliest_date: { full: '가장 이른 날짜', short: '가장 이른', description: '이 속성에서 가장 이른 날짜를 찾습니다.' },
  latest_date: { full: '가장 늦은 날짜', short: '가장 늦은', description: '이 속성에서 가장 늦은 날짜를 찾습니다.' },
  date_range: { full: '날짜 범위', short: '범위', description: '이 속성의 가장 이른 날짜와 가장 늦은 날짜 사이의 기간을 계산합니다.' },
  count_per_group: { full: '그룹별 항목 수', short: '개수' },
  percent_per_group: { full: '그룹별 비율', short: '비율' },
  show_original: { full: '원래 값 표시', short: '원래 값 표시' },
};

/** Calculate submenu buckets. */
export const AGGREGATION_BUCKETS: { id: string; label: string; aggregators: string[] }[] = [
  { id: 'count', label: '개수', aggregators: ['count', 'count_values', 'unique', 'empty', 'not_empty', 'checked', 'unchecked'] },
  { id: 'percent', label: '비율', aggregators: ['percent_empty', 'percent_not_empty', 'percent_checked', 'percent_unchecked'] },
  { id: 'more_options', label: '기타 옵션', aggregators: ['sum', 'average', 'median', 'min', 'max', 'range'] },
  { id: 'date', label: '날짜', aggregators: ['earliest_date', 'latest_date', 'date_range'] },
];

export function aggregatorsFor(prop: PropertySchema | undefined): string[] {
  if (!prop) return ['count'];
  const meta = propertyTypeMeta(prop.type);
  if (prop.type === 'formula' || prop.type === 'rollup') {
    const rt = (prop as any).formula2?.result_type?.type ?? (prop as any).target_property_type;
    if (rt === 'date') return AGG_DATE;
    if (rt === 'checkbox' || rt === 'boolean') return AGG_CHECKBOX;
    if (rt === 'text' || rt === 'string') return AGG_TEXT;
    return AGG_NUMBER;
  }
  return meta.aggregations.filter((a) => a !== 'show_unique');
}

// ---------- number formats ---------

export const NUMBER_FORMATS: { id: string; label: string; currency?: string }[] = [
  { id: 'number', label: '숫자' }, { id: 'number_with_commas', label: '쉼표가 있는 숫자' }, { id: 'percent', label: '퍼센트' },
  { id: 'dollar', label: '미국 달러', currency: 'USD' }, { id: 'australian_dollar', label: '호주 달러', currency: 'AUD' },
  { id: 'canadian_dollar', label: '캐나다 달러', currency: 'CAD' }, { id: 'singapore_dollar', label: '싱가포르 달러', currency: 'SGD' },
  { id: 'euro', label: '유로', currency: 'EUR' }, { id: 'pound', label: '파운드', currency: 'GBP' }, { id: 'yen', label: '엔', currency: 'JPY' },
  { id: 'ruble', label: '루블', currency: 'RUB' }, { id: 'rupee', label: '루피', currency: 'INR' }, { id: 'won', label: '원', currency: 'KRW' },
  { id: 'yuan', label: '위안', currency: 'CNY' }, { id: 'real', label: '헤알', currency: 'BRL' }, { id: 'lira', label: '리라', currency: 'TRY' },
  { id: 'rupiah', label: '루피아', currency: 'IDR' }, { id: 'franc', label: '프랑', currency: 'CHF' }, { id: 'hong_kong_dollar', label: '홍콩 달러', currency: 'HKD' },
  { id: 'new_zealand_dollar', label: '뉴질랜드 달러', currency: 'NZD' }, { id: 'krona', label: '스웨덴 크로나', currency: 'SEK' },
  { id: 'norwegian_krone', label: '노르웨이 크로네', currency: 'NOK' }, { id: 'mexican_peso', label: '멕시코 페소', currency: 'MXN' },
  { id: 'rand', label: '랜드', currency: 'ZAR' }, { id: 'new_taiwan_dollar', label: '대만 달러', currency: 'TWD' },
  { id: 'danish_krone', label: '덴마크 크로네', currency: 'DKK' }, { id: 'zloty', label: '즈워티', currency: 'PLN' }, { id: 'baht', label: '바트', currency: 'THB' },
  { id: 'forint', label: '포린트', currency: 'HUF' }, { id: 'koruna', label: '코루나', currency: 'CZK' }, { id: 'shekel', label: '셰켈', currency: 'ILS' },
  { id: 'chilean_peso', label: '칠레 페소', currency: 'CLP' }, { id: 'philippine_peso', label: '필리핀 페소', currency: 'PHP' },
  { id: 'dirham', label: '디르함', currency: 'AED' }, { id: 'colombian_peso', label: '콜롬비아 페소', currency: 'COP' }, { id: 'riyal', label: '리얄', currency: 'SAR' },
  { id: 'ringgit', label: '링깃', currency: 'MYR' }, { id: 'leu', label: '레우', currency: 'RON' }, { id: 'argentine_peso', label: '아르헨티나 페소', currency: 'ARS' },
  { id: 'uruguayan_peso', label: '우루과이 페소', currency: 'UYU' }, { id: 'peruvian_sol', label: '페루 솔', currency: 'PEN' },
  { id: 'vietnamese_dong', label: '베트남 동', currency: 'VND' }, { id: 'pakistani_rupee', label: '파키스탄 루피', currency: 'PKR' },
  { id: 'nigerian_naira', label: '나이지리아 나이라', currency: 'NGN' }, { id: 'bitcoin', label: '비트코인', currency: 'BTC' },
];

export const ZERO_DECIMAL_FORMATS = new Set(['yen', 'won', 'vietnamese_dong']);

export const NUMBER_PRECISIONS: { id: string; label: string; digits: number | null }[] = [
  { id: 'precision_uncapped', label: '기본값', digits: null },
  { id: 'precision_0', label: '1', digits: 0 },
  { id: 'precision_1', label: '1.0', digits: 1 },
  { id: 'precision_2', label: '1.00', digits: 2 },
  { id: 'precision_3', label: '1.000', digits: 3 },
  { id: 'precision_4', label: '1.0000', digits: 4 },
  { id: 'precision_5', label: '1.00000', digits: 5 },
];

// ---------- date / time formats ---------

export const DATE_FORMATS: { id: string; label: string }[] = [
  { id: 'll', label: '전체 날짜' }, { id: 'MMM d', label: '짧은 날짜' }, { id: 'MM/DD/YYYY', label: '월/일/연도' },
  { id: 'DD/MM/YYYY', label: '일/월/연도' }, { id: 'Year / month / day', label: '연도/월/일' }, { id: 'relative', label: '상대적' },
];

export const TIME_FORMATS: { id: string; label: string; stored: string }[] = [
  { id: 'hidden', label: '숨김', stored: ' ' },
  { id: '12h', label: '12시간제', stored: 'h:mm A' },
  { id: '24h', label: '24시간제', stored: 'H:mm' },
];

export function timeFormatId(stored: string | undefined): string {
  if (stored === ' ') return 'hidden';
  if (stored === 'H:mm') return '24h';
  return '12h';
}

export const REMINDER_OPTIONS_DATE = [
  { unit: 'none' }, { unit: 'day', value: 0, time: '09:00' }, { unit: 'day', value: 1, time: '09:00' }, { unit: 'day', value: 2, time: '09:00' }, { unit: 'week', value: 1, time: '09:00' },
] as const;
export const REMINDER_OPTIONS_DATETIME = [
  { unit: 'none' }, { unit: 'minute', value: 0 }, { unit: 'minute', value: 5 }, { unit: 'minute', value: 10 }, { unit: 'minute', value: 15 }, { unit: 'minute', value: 30 },
  { unit: 'hour', value: 1 }, { unit: 'hour', value: 2 }, { unit: 'day', value: 1, time: '09:00' }, { unit: 'day', value: 2, time: '09:00' },
] as const;

// ---------- select / status ---------

export const OPTION_COLORS = ['default', 'gray', 'brown', 'orange', 'yellow', 'green', 'blue', 'purple', 'pink', 'red'] as const;

/** New option color: a color not used yet by existing options; random when all are used. */
export function nextOptionColor(existing: SelectOption[] | undefined, rand: () => number = Math.random): string {
  const used = new Set((existing ?? []).map((o) => o.color));
  const free = OPTION_COLORS.filter((c) => !used.has(c));
  const pool = free.length ? free : [...OPTION_COLORS];
  return pool[Math.floor(rand() * pool.length)] ?? 'default';
}

export function newOptionId(): string {
  return globalThis.crypto.randomUUID();
}

/** Default status options/groups: 시작 전 / 진행 중 / 완료 in 할 일 / 진행 중 / 완료 (same names as the server's template seed). */
export function defaultStatusSchema(): { options: SelectOption[]; groups: StatusGroup[]; defaultOption: string } {
  const notStarted = { id: newOptionId(), value: '시작 전', color: 'default' };
  const inProgress = { id: newOptionId(), value: '진행 중', color: 'blue' };
  const done = { id: newOptionId(), value: '완료', color: 'green' };
  return {
    options: [notStarted, inProgress, done],
    groups: [
      { id: newOptionId(), name: STATUS_GROUP_NAMES.todo, color: 'gray', optionIds: [notStarted.id] },
      { id: newOptionId(), name: STATUS_GROUP_NAMES.in_progress, color: 'blue', optionIds: [inProgress.id] },
      { id: newOptionId(), name: STATUS_GROUP_NAMES.complete, color: 'green', optionIds: [done.id] },
    ],
    defaultOption: notStarted.value,
  };
}

/**
 * The three fixed status groups. Group names can't be renamed in the app, so the name says which group it is:
 * new data uses the Korean names, data made before the translation still has the English ones.
 */
export type StatusGroupRole = 'todo' | 'in_progress' | 'complete';
export const STATUS_GROUP_NAMES: Record<StatusGroupRole, string> = { todo: '할 일', in_progress: '진행 중', complete: '완료' };
const STATUS_GROUP_ALIASES: Record<string, StatusGroupRole> = {
  'to-do': 'todo', 'to do': 'todo', todo: 'todo', '할 일': 'todo',
  'in progress': 'in_progress', '진행 중': 'in_progress',
  complete: 'complete', completed: 'complete', '완료': 'complete',
};
const STATUS_GROUP_ORDER: StatusGroupRole[] = ['todo', 'in_progress', 'complete'];

/** Which fixed group a status group is (English or Korean name; the position when the name is unknown). */
export function statusGroupRole(groups: readonly { name?: string }[] | undefined, index: number): StatusGroupRole | null {
  const g = groups?.[index];
  if (!g) return null;
  const byName = STATUS_GROUP_ALIASES[String(g.name ?? '').trim().toLowerCase()];
  if (byName) return byName;
  return groups!.length === 3 ? STATUS_GROUP_ORDER[index] : null;
}

/** The status group with a role (old English or new Korean name). */
export function findStatusGroup<G extends { name?: string }>(groups: readonly G[] | undefined, role: StatusGroupRole): G | undefined {
  const list = groups ?? [];
  const i = list.findIndex((_, j) => statusGroupRole(list, j) === role);
  return i >= 0 ? list[i] : undefined;
}

/** Display name of a status group: the old English names show in Korean. */
export function statusGroupLabel(name: string | undefined): string {
  const role = STATUS_GROUP_ALIASES[String(name ?? '').trim().toLowerCase()];
  return role ? STATUS_GROUP_NAMES[role] : String(name ?? '');
}

/** Does `groupName` (a stored aggregation / filter / group-by reference) name group `g`? Old English and new Korean names match each other. */
export function statusGroupMatches(g: { id?: string; name?: string }, groupName: unknown): boolean {
  if (typeof groupName !== 'string' || !groupName) return false;
  if (g.id === groupName || g.name === groupName) return true;
  const a = STATUS_GROUP_ALIASES[String(g.name ?? '').trim().toLowerCase()];
  return !!a && a === STATUS_GROUP_ALIASES[groupName.trim().toLowerCase()];
}

// ---------- group-by defaults ---------

export function defaultGroupBy(prop: PropertySchema, propId: string, opts?: { board?: boolean }): GroupBy {
  const base: GroupBy = { type: prop.type, property: propId, hideEmptyGroups: !opts?.board, sort: { type: 'ascending' } };
  switch (prop.type as string) {
    case 'select': case 'multi_select': case 'person': case 'created_by': case 'last_edited_by': case 'checkbox':
      return { ...base, sort: { type: 'manual' } };
    case 'status':
      // tables and boards both default to "Status by: Option"
      return { ...base, groupBy: 'option', sort: { type: 'ascending' } };
    case 'date': case 'created_time': case 'last_edited_time': case 'last_visited_time':
      return { ...base, groupBy: 'relative' };
    case 'text': case 'title': case 'url': case 'email': case 'phone_number':
      return { ...base, groupBy: 'exact' };
    case 'number':
      return { ...base, groupBy: { type: 'unique' }, start: 0, end: 1000, size: 100 };
    default:
      return base;
  }
}

export function isGroupable(prop: PropertySchema | undefined): boolean {
  return !!prop && propertyTypeMeta(prop.type).groupable;
}

/** Board grouping candidates in preference order (status → select → person → multi-select → relation). */
export function pickBoardGroupProperty(schema: Record<string, PropertySchema>): string | undefined {
  const order = ['status', 'select', 'person', 'multi_select', 'relation'];
  for (const t of order) {
    const id = Object.keys(schema).find((k) => schema[k].type === t);
    if (id) return id;
  }
  return undefined;
}

// ---------- view types ---------

export interface ViewTypeMeta {
  type: string;
  label: string;
  icon: string;
  propertiesKey: string | null;
  defaultPeek: 'side_peek' | 'center_peek';
  addMenu: boolean;
}

/** Add-view grid order: Table, Board, Gallery, List / Chart, Dashboard, Timeline, Feed / Map, Calendar, Form. */
export const VIEW_TYPES: ViewTypeMeta[] = [
  { type: 'table', label: '표', icon: 'dbViewTable', propertiesKey: 'table_properties', defaultPeek: 'side_peek', addMenu: true },
  { type: 'board', label: '보드', icon: 'dbViewBoard', propertiesKey: 'board_properties', defaultPeek: 'side_peek', addMenu: true },
  { type: 'gallery', label: '갤러리', icon: 'dbViewGallery', propertiesKey: 'gallery_properties', defaultPeek: 'center_peek', addMenu: true },
  { type: 'list', label: '리스트', icon: 'dbViewList', propertiesKey: 'list_properties', defaultPeek: 'side_peek', addMenu: true },
  { type: 'chart', label: '차트', icon: 'dbViewChart', propertiesKey: null, defaultPeek: 'side_peek', addMenu: true },
  { type: 'dashboard', label: '대시보드', icon: 'dbViewDashboard', propertiesKey: null, defaultPeek: 'side_peek', addMenu: true },
  { type: 'timeline', label: '타임라인', icon: 'dbViewTimeline', propertiesKey: 'timeline_properties', defaultPeek: 'side_peek', addMenu: true },
  { type: 'feed', label: '피드', icon: 'dbViewFeed', propertiesKey: 'feed_properties', defaultPeek: 'center_peek', addMenu: true },
  { type: 'map', label: '지도', icon: 'dbViewMap', propertiesKey: null, defaultPeek: 'center_peek', addMenu: true },
  { type: 'calendar', label: '캘린더', icon: 'dbViewCalendar', propertiesKey: 'calendar_properties', defaultPeek: 'center_peek', addMenu: true },
  { type: 'form', label: '양식', icon: 'dbViewForm', propertiesKey: null, defaultPeek: 'side_peek', addMenu: true },
  // wiki "Home": the wiki page's own content; never offered in add-view / layout pickers
  { type: 'page', label: '홈', icon: 'home', propertiesKey: null, defaultPeek: 'side_peek', addMenu: false },
];

/** Layout picker order inside View settings › Layout (3 columns). */
export const LAYOUT_PICKER_ORDER = ['table', 'board', 'timeline', 'calendar', 'list', 'gallery', 'chart', 'feed', 'map', 'dashboard'];

export function viewTypeMeta(type: string | undefined): ViewTypeMeta {
  return VIEW_TYPES.find((v) => v.type === type) ?? VIEW_TYPES[0];
}

export function propertiesKeyFor(type: string | undefined): string {
  return viewTypeMeta(type).propertiesKey ?? 'table_properties';
}

export const PEEK_MODES = [
  { id: 'side_peek', label: '사이드 보기', icon: 'sidePeek' },
  { id: 'center_peek', label: '가운데 보기', icon: 'centerPeek' },
  { id: 'full_page', label: '전체 페이지', icon: 'fullPage' },
] as const;

export const LOAD_LIMITS = [10, 25, 50, 100] as const;
export const DEFAULT_LOAD_LIMIT = 25;
export const DEFAULT_COLUMN_WIDTH = 200;
export const DEFAULT_TITLE_WIDTH = 280;
