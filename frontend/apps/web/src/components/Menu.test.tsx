import { afterEach, expect, it, vi } from 'vitest';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { Menu, type MenuDef } from './Menu.tsx';

(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;
// jsdom에 없는 브라우저 API
Element.prototype.scrollIntoView ??= () => {};
(globalThis as any).ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} };

let root: Root | undefined;
afterEach(() => act(() => root?.unmount()));

async function renderMenu(keyTarget?: 'window') {
  const onSelect = vi.fn();
  const def: MenuDef = { sections: [{ items: [{ id: 'h1', label: '제목 1', onSelect }] }] };
  const host = document.createElement('div');
  document.body.append(host);
  root = createRoot(host);
  await act(async () => root!.render(<Menu def={def} close={() => {}} externalQuery="" keyTarget={keyTarget} />));
  const tab = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true });
  await act(async () => { window.dispatchEvent(tab); });
  return { onSelect, tab };
}

it('본문 인라인 메뉴(슬래시 등)는 Tab으로 선택된 항목을 고른다', async () => {
  const { onSelect, tab } = await renderMenu('window');
  expect(onSelect).toHaveBeenCalledOnce();
  expect(tab.defaultPrevented).toBe(true);
});

it('일반 메뉴의 Tab은 그대로 둔다', async () => {
  const { onSelect, tab } = await renderMenu();
  expect(onSelect).not.toHaveBeenCalled();
  expect(tab.defaultPrevented).toBe(false);
});
