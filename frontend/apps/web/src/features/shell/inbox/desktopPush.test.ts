import { expect, it, vi } from 'vitest';

vi.hoisted(() => {
  window.matchMedia ??= ((query: string) => ({
    matches: false, media: query, onchange: null,
    addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {}, dispatchEvent: () => false,
  })) as any;
});

import { installDesktopPush } from './desktopPush.ts';

it('asks for notification permission once, on the first click', () => {
  const requestPermission = vi.fn(() => Promise.resolve('default'));
  (window as any).Notification = { permission: 'default', requestPermission };
  installDesktopPush();
  expect(requestPermission).not.toHaveBeenCalled();
  window.dispatchEvent(new Event('pointerdown'));
  window.dispatchEvent(new Event('pointerdown'));
  expect(requestPermission).toHaveBeenCalledTimes(1);
});
