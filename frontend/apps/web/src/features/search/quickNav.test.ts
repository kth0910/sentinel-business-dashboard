import { beforeAll, describe, expect, it } from 'vitest';

// jsdom에는 matchMedia가 없는데 화면 저장소가 불러올 때 읽는다. 스텁을 둔 뒤 앱 모듈을 불러온다.
let quickNav: typeof import('./quickNav.tsx');
beforeAll(async () => {
  window.matchMedia ??= ((query: string) => ({ matches: false, media: query, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {}, dispatchEvent: () => false, onchange: null })) as typeof window.matchMedia;
  quickNav = await import('./quickNav.tsx');
});

const ids = (q: string) => quickNav.quickNavRows(q).map((r) => r.id);

describe('빠른 이동 바로가기', () => {
  it('AI가 꺼져 있으면 AI 바로가기(새 채팅·AI·회의록·라이브러리)가 없다', () => {
    const all = ['ai', 'chat', 'calendar', 'library', 'meetings', 'new', 'coolnotion', '새 채팅', '인공지능', '회의', '라이브러리'].flatMap(ids);
    for (const id of ['action:ai', 'action:new-chat', 'action:meetings', 'action:library']) expect(all).not.toContain(id);
  });

  it('다른 바로가기는 그대로 나온다', () => {
    // 이름은 화면 언어로 바뀌므로 번역하지 않는 별칭(start·preferences)과 한국어 이름으로 찾는다
    expect([...ids('start'), ...ids('홈')]).toContain('action:home');
    expect([...ids('preferences'), ...ids('설정')]).toContain('action:settings');
  });
});
