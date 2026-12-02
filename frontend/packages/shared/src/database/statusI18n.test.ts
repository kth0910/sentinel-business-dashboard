// Korean default names for status groups / options and sprint statuses, and data made before the translation
// (English names) still working: comparisons go by group / sprint-status role, not by the stored name.
import { describe, expect, it } from 'vitest';
import type { BlockRecord, CollectionRecord, PropertySchema } from '../records.ts';
import { aggregate } from '../relation/aggregate.ts';
import { aggregateRows } from './aggregations.ts';
import { matchesFilter, relativeSprintIds } from './filters.ts';
import { defaultStatusSchema, findStatusGroup, statusGroupLabel, statusGroupMatches, statusGroupRole } from './schema.ts';
import { nextSprintName, planSprintCompletion, sprintStatusOf, type SprintInfo } from './sprints.ts';
import { SPRINT_ROLES, isCompleteStatus, sprintStatusName, sprintStatusRole } from './tasks.ts';
import type { QueryContext, Schema } from './types.ts';
import { compareValues, encodeSelect, encodeValueAs, valueToText } from './values.ts';

const oldStatus: PropertySchema = {
  name: 'Status', type: 'status',
  options: [{ id: 's1', value: 'Not started', color: 'default' }, { id: 's2', value: 'In progress', color: 'blue' }, { id: 's3', value: 'Done', color: 'green' }],
  groups: [
    { id: 'g1', name: 'To-do', color: 'gray', optionIds: ['s1'] },
    { id: 'g2', name: 'In progress', color: 'blue', optionIds: ['s2'] },
    { id: 'g3', name: 'Complete', color: 'green', optionIds: ['s3'] },
  ],
  defaultOption: 'Not started',
};

function newStatus(): PropertySchema {
  const s = defaultStatusSchema();
  return { name: '상태', type: 'status', options: s.options, groups: s.groups, defaultOption: s.defaultOption };
}

const row = (id: string, properties: Record<string, unknown>, parent = 'c1'): BlockRecord => ({ id, type: 'page', parent_id: parent, parent_table: 'collection', alive: true, properties } as unknown as BlockRecord);

describe('status groups', () => {
  it('new status properties get Korean options and groups', () => {
    const s = defaultStatusSchema();
    expect(s.options.map((o) => o.value)).toEqual(['시작 전', '진행 중', '완료']);
    expect(s.groups.map((g) => g.name)).toEqual(['할 일', '진행 중', '완료']);
    expect(s.defaultOption).toBe('시작 전');
  });

  it('group role from the English or Korean name, else the position', () => {
    expect([0, 1, 2].map((i) => statusGroupRole(oldStatus.groups as { name: string }[], i))).toEqual(['todo', 'in_progress', 'complete']);
    expect([0, 1, 2].map((i) => statusGroupRole(newStatus().groups as { name: string }[], i))).toEqual(['todo', 'in_progress', 'complete']);
    expect(statusGroupRole([{ name: 'A' }, { name: 'B' }, { name: 'C' }], 2)).toBe('complete');
    expect(findStatusGroup(oldStatus.groups as { id: string; name: string }[], 'complete')?.id).toBe('g3');
  });

  it('labels: old English group names show in Korean, other names as they are', () => {
    expect(statusGroupLabel('Complete')).toBe('완료');
    expect(statusGroupLabel('To-do')).toBe('할 일');
    expect(statusGroupLabel('완료')).toBe('완료');
    expect(statusGroupLabel('Backlog')).toBe('Backlog');
    expect(statusGroupMatches({ name: 'Complete' }, '완료')).toBe(true);
    expect(statusGroupMatches({ name: '할 일' }, 'To-do')).toBe(true);
    expect(statusGroupMatches({ name: '할 일' }, 'Complete')).toBe(false);
  });

  it('an old status property with group "Complete" still counts as done', () => {
    expect(isCompleteStatus(oldStatus, 'Done')).toBe(true);
    expect(isCompleteStatus(oldStatus, 'In progress')).toBe(false);
    const s = newStatus();
    expect(isCompleteStatus(s, '완료')).toBe(true);
    expect(isCompleteStatus(s, '진행 중')).toBe(false);
  });

  it('group filters and per-group calculations match old and new group names', () => {
    const schema: Schema = { title: { name: '이름', type: 'title' }, st: oldStatus };
    const ctx: QueryContext = { now: 0 };
    const done = row('r1', { st: encodeSelect(['Done']) });
    const todo = row('r2', { st: encodeSelect(['Not started']) });
    const leaf = (value: string) => ({ property: 'st', filter: { operator: 'status_is', value: { type: 'is_group', value } } });
    expect(matchesFilter(done, { operator: 'and', filters: [leaf('완료')] } as never, schema, ctx)).toBe(true);
    expect(matchesFilter(todo, { operator: 'and', filters: [leaf('완료')] } as never, schema, ctx)).toBe(false);
    expect(aggregateRows([done, todo], { property: 'st', aggregator: { operator: 'count_per_group', groupName: '완료' } }, schema, ctx).display).toBe('1');
    // rollup per group: the statusGroupOf callback returns the stored (old English) name
    const res = aggregate([{ type: 'text', value: 'Done' }, { type: 'text', value: 'Not started' }] as never, { operator: 'count_per_group', groupName: '완료' }, { statusGroupOf: (o) => (o === 'Done' ? 'Complete' : 'To-do') });
    expect(res.value).toEqual({ type: 'number', value: 1 });
  });
});

describe('checkbox text', () => {
  it('shows Korean text, keeps the stored Yes/No, and reads Korean and English text back', () => {
    expect(valueToText({ kind: 'checkbox', checked: true })).toBe('체크됨');
    expect(valueToText({ kind: 'checkbox', checked: false })).toBe('체크 해제됨');
    const box = { name: '완료', type: 'checkbox' } as PropertySchema;
    for (const t of ['체크됨', '예', 'Yes', 'true']) expect(encodeValueAs({ kind: 'text', text: t }, box)).toEqual([['Yes']]);
    for (const t of ['체크 해제됨', '아니요', 'No']) expect(encodeValueAs({ kind: 'text', text: t }, box)).toEqual([['No']]);
  });
});

describe('text sort order', () => {
  it('sorts in Korean order: Hangul before Latin, numbers by value, case ignored', () => {
    const texts = ['banana', '나무', 'Apple', '가방', 'item 10', 'item 2'];
    const sorted = [...texts].sort((a, b) => compareValues({ kind: 'text', text: a }, { kind: 'text', text: b }));
    expect(sorted).toEqual(['가방', '나무', 'Apple', 'banana', 'item 2', 'item 10']);
  });
});

describe('sprint statuses', () => {
  const statusOptions = (names: string[]) => names.map((value, i) => ({ id: `o${i}`, value, color: 'default' }));
  const info = (names: string[]): SprintInfo => ({
    tasks: { id: 'tasks', schema: {}, space_id: 'sp' } as unknown as CollectionRecord,
    sprints: { id: 'sprints', schema: { title: { name: '스프린트 이름', type: 'title' }, ss: { name: '스프린트 상태', type: 'select', options: statusOptions(names) } } } as unknown as CollectionRecord,
    settings: { duration_weeks: 2, start_day: 1, incomplete_tasks: 'backlog', automated: false },
    sprintRel: 'sr', tasksRel: 'tr', statusProp: 'ss', datesProp: 'dd',
  });
  const sprint = (id: string, title: string, st: string) => row(id, { title: [[title]], ss: [[st]] }, 'sprints');

  it('roles of English and Korean option names', () => {
    expect(['Current', 'next', 'Last', 'Past', 'Future'].map(sprintStatusRole)).toEqual(['Current', 'Next', 'Last', 'Past', 'Future']);
    expect(['현재', '다음', '지난', '이전', '예정'].map(sprintStatusRole)).toEqual(['Current', 'Next', 'Last', 'Past', 'Future']);
    expect(sprintStatusRole('Backlog')).toBeNull();
    expect(sprintStatusOf(sprint('a', '스프린트 1', '현재'), { statusProp: 'ss' })).toBe('Current');
    expect(sprintStatusName(undefined, 'Last')).toBe('지난');
  });

  it('completing a sprint writes Korean names in a new Sprints database', () => {
    const plan = planSprintCompletion(info(['현재', '다음', '지난', '이전', '예정']), {
      sprints: [sprint('a', '스프린트 1', '현재'), sprint('b', '스프린트 2', '다음')], tasks: [],
    }, { incomplete: 'backlog', today: '2026-10-20', newId: () => 'new' });
    expect(plan.writes.map((w) => [w.rowId, (w.value as unknown as string[][])[0][0]])).toEqual([['a', '지난'], ['b', '현재']]);
    expect(plan.creates.map((c) => [c.properties.title, c.properties.ss])).toEqual([[[['스프린트 3']], [['다음']]]]);
  });

  it('completing a sprint keeps English names in a Sprints database made before the translation', () => {
    const plan = planSprintCompletion(info(['Current', 'Next', 'Last', 'Past', 'Future']), {
      sprints: [sprint('p', 'Sprint 1', 'Last'), sprint('a', 'Sprint 2', 'Current'), sprint('b', 'Sprint 3', 'Next')], tasks: [],
    }, { incomplete: 'backlog', today: '2026-10-20', newId: () => 'new' });
    expect(plan.writes.map((w) => [w.rowId, (w.value as unknown as string[][])[0][0]])).toEqual([['p', 'Past'], ['a', 'Last'], ['b', 'Current']]);
    expect(plan.creates.map((c) => [c.properties.title, c.properties.ss])).toEqual([[[['Sprint 4']], [['Next']]]]);
  });

  it('next sprint name keeps the latest prefix', () => {
    expect(nextSprintName([])).toBe('스프린트 1');
    expect(nextSprintName([sprint('a', 'Sprint 2', 'Current')])).toBe('Sprint 3');
    expect(nextSprintName([sprint('a', 'Sprint 2', 'Last'), sprint('b', '스프린트 3', 'Current')])).toBe('스프린트 4');
  });

  it('"current sprint" relation filters find Korean and English sprint statuses', () => {
    for (const names of [['현재', '다음'], ['Current', 'Next']]) {
      const col = { schema: { title: { name: '이름', type: 'title' }, ss: { name: '스프린트 상태', type: 'select', options: statusOptions(names) } }, format: { app_uri_map: { [SPRINT_ROLES.status]: 'ss' } } };
      const rows = [sprint('a', '1', names[0]), sprint('b', '2', names[1])];
      const ctx: QueryContext = { getRecord: (t, id) => (t === 'collection' && id === 'sprints' ? col : undefined), rowsOf: () => rows };
      const prop = { name: '스프린트', type: 'relation', collection_id: 'sprints' } as PropertySchema;
      expect(relativeSprintIds(prop, 'current_sprint', ctx)).toEqual(['a']);
      expect(relativeSprintIds(prop, 'next_sprint', ctx)).toEqual(['b']);
    }
  });
});
