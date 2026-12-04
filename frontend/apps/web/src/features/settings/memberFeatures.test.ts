import { beforeAll, describe, expect, it } from 'vitest';
import { DOMAIN_JOIN_ENABLED, TEMPORARY_MEMBERS_ENABLED } from './memberFeatures.ts';

// jsdom에는 matchMedia가 없는데 화면 저장소가 불러올 때 읽는다. 스텁을 둔 뒤 앱 모듈을 불러온다.
let searchIndex: typeof import('./searchIndex.ts');
beforeAll(async () => {
  window.matchMedia ??= ((query: string) => ({ matches: false, media: query, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {}, dispatchEvent: () => false, onchange: null })) as typeof window.matchMedia;
  searchIndex = await import('./searchIndex.ts');
});

const sources = import.meta.glob(['../../**/*.{ts,tsx}', '!../../**/*.test.{ts,tsx}'], { query: '?raw', import: 'default', eager: true }) as Record<string, string>;
// glob 키는 이 파일(src/features/settings) 기준 상대 경로다. src 기준 경로로 바꿔 찾는다.
const bySrcPath = Object.fromEntries(Object.entries(sources).map(([key, text]) => [new URL(key, 'http://x/src/features/settings/').pathname.replace('/src/', ''), text]));
const source = (path: string) => bySrcPath[path] ?? '';

describe('도메인 참여·임시 멤버 숨기기', () => {
  it('두 값은 꺼져 있다', () => {
    expect(DOMAIN_JOIN_ENABLED).toBe(false);
    expect(TEMPORARY_MEMBERS_ENABLED).toBe(false);
  });

  it('설정 검색에 허용 이메일 도메인 항목이 없다', () => {
    const hits = searchIndex.searchSettings('auto join', () => true);
    expect(hits.filter((h) => h.id?.startsWith('allowed-email-domains'))).toEqual([]);
    expect(searchIndex.searchSettings('trusted domain', () => true).filter((h) => h.id?.startsWith('allowed-email-domains'))).toEqual([]);
  });

  it('워크스페이스 설정은 DOMAIN_JOIN_ENABLED를 참조한다', () => {
    const text = source('features/settings/sections/workspace.tsx');
    expect(text).toContain('DOMAIN_JOIN_ENABLED');
    expect(text).toMatch(/DOMAIN_JOIN_ENABLED\s*&&\s*owner\s*&&\s*<AllowedDomains|owner\s*&&\s*DOMAIN_JOIN_ENABLED\s*&&\s*<AllowedDomains/);
  });

  it('사람 설정은 TEMPORARY_MEMBERS_ENABLED를 참조하고 안내 문구를 담고 있다', () => {
    const text = source('features/settings/sections/people.tsx');
    expect(text).toContain('TEMPORARY_MEMBERS_ENABLED');
    expect(text).toContain('Sentinel Workspace 계정이 있는 사람만 추가할 수 있습니다. 계정이 없으면 시스템 관리자에게 발급을 요청하세요.');
  });

  it('온보딩 초대는 실패를 잡는다', () => {
    const text = source('features/auth/OnboardingPage.tsx');
    const start = text.indexOf('const sendInvites');
    const end = text.indexOf('const onPhoto');
    expect(start).toBeGreaterThan(-1);
    expect(text.slice(start, end)).toContain('catch');
  });
});
