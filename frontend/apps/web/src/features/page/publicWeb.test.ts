import { describe, expect, it } from 'vitest';
import { PUBLIC_WEB_ENABLED } from './publicWeb.ts';

// 소스를 문자열로 읽는다(ai/enabled.test.ts와 같은 방식).
const sources = import.meta.glob(['../../**/*.{ts,tsx}', '!../../**/*.test.{ts,tsx}'], { query: '?raw', import: 'default', eager: true }) as Record<string, string>;
const bySrcPath = Object.fromEntries(Object.entries(sources).map(([key, text]) => [new URL(key, 'http://x/src/features/page/').pathname.replace('/src/', ''), text]));

// 웹 게시·공개 링크 진입점: 각 파일은 PUBLIC_WEB_ENABLED로 막는다(코드는 지우지 않는다).
const GATED = [
  'features/page/ShareMenu.tsx',
  'features/page/PageView.tsx',
  'features/settings/SettingsModal.tsx',
  'features/settings/searchIndex.ts',
  'features/settings/sections/workspace.tsx',
  'features/shell/teamspaces.tsx',
];

describe('웹 게시와 공개 링크 숨기기', () => {
  it('PUBLIC_WEB_ENABLED는 꺼져 있다', () => {
    expect(PUBLIC_WEB_ENABLED).toBe(false);
  });

  it.each(GATED)('%s 는 PUBLIC_WEB_ENABLED를 참조한다', (path) => {
    expect(bySrcPath[path], `${path} 소스를 찾지 못했다`).toBeTypeOf('string');
    expect(bySrcPath[path]).toContain('PUBLIC_WEB_ENABLED');
  });

  it('공개 사이트 코드는 지워지지 않았다', () => {
    for (const path of ['features/page/PublicPage.tsx', 'lib/router.ts']) expect(bySrcPath[path], path).toBeTypeOf('string');
  });
});
