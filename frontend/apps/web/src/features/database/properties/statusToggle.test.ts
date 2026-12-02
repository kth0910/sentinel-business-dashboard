import { beforeAll, describe, expect, it } from 'vitest';
import type { PropertySchema } from '@nc/shared/records.ts';
import { defaultStatusSchema } from '@nc/shared/database/index.ts';

// jsdom에는 matchMedia가 없는데 화면 저장소가 불러올 때 읽는다. 스텁을 둔 뒤 앱 모듈을 불러온다.
let statusToggleTarget: typeof import('./PropertyCell.tsx').statusToggleTarget;
beforeAll(async () => {
  window.matchMedia ??= ((query: string) => ({ matches: false, media: query, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {}, dispatchEvent: () => false, onchange: null })) as typeof window.matchMedia;
  ({ statusToggleTarget } = await import('./PropertyCell.tsx'));
});

// Status › Display as › Checkbox: the target option comes from the group role, so a status property made
// before the translation (groups "To-do" / "Complete") and a new one (groups "할 일" / "완료") both toggle.
describe('statusToggleTarget', () => {
  it('old English groups', () => {
    const prop = {
      name: 'Status', type: 'status',
      options: [{ id: 's1', value: 'Not started', color: 'default' }, { id: 's3', value: 'Done', color: 'green' }],
      groups: [
        { id: 'g1', name: 'To-do', color: 'gray', optionIds: ['s1'] },
        { id: 'g2', name: 'In progress', color: 'blue', optionIds: [] },
        { id: 'g3', name: 'Complete', color: 'green', optionIds: ['s3'] },
      ],
    } as PropertySchema;
    expect(statusToggleTarget(prop, true)).toBe('Done');
    expect(statusToggleTarget(prop, false)).toBe('Not started');
  });

  it('new Korean groups', () => {
    const s = defaultStatusSchema();
    const prop = { name: '상태', type: 'status', options: s.options, groups: s.groups } as PropertySchema;
    expect(statusToggleTarget(prop, true)).toBe('완료');
    expect(statusToggleTarget(prop, false)).toBe('시작 전');
  });
});
