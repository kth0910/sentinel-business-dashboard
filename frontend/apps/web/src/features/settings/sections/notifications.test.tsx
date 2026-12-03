import { afterEach, expect, it, vi } from 'vitest';

vi.hoisted(() => {
  // jsdom에는 matchMedia가 없는데 화면 저장소가 불러올 때 읽는다
  window.matchMedia ??= ((query: string) => ({
    matches: false, media: query, onchange: null,
    addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {}, dispatchEvent: () => false,
  })) as any;
});

import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MAIL_SLACK_ENABLED, NotificationsSection } from './notifications.tsx';

(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;

let root: Root | undefined;
afterEach(() => act(() => root?.unmount()));

it('메일·Slack·Discord·Teams 알림 설정은 화면에 보이지 않는다', async () => {
  expect(MAIL_SLACK_ENABLED).toBe(false);
  const host = document.createElement('div');
  document.body.append(host);
  root = createRoot(host);
  await act(async () => root!.render(<NotificationsSection />));
  const text = host.textContent ?? '';
  expect(text).not.toContain('Discord');
  expect(text).not.toContain('Microsoft Teams');
  expect(text).not.toContain('Slack');
  expect(text).not.toContain('이메일 알림');
  expect(text).not.toContain('워크스페이스 요약');
});
