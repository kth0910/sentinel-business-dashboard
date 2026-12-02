import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// pages the fake server still lets us read
const server = vi.hoisted(() => ({ readable: new Set<string>() }));

vi.mock('../../lib/api.ts', () => ({
  api: vi.fn(async (_name: string, { pageId }: { pageId: string }) => ({
    recordMap: server.readable.has(pageId)
      ? { block: { [pageId]: { value: { id: pageId, version: 1, type: 'page' }, role: 'editor' } } }
      : {},
  })),
}));

import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';

(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;

let host: HTMLDivElement;
let root: Root;
let mod: typeof import('./usePageLoader.ts');

function Probe({ pageId }: { pageId: string }) {
  return <span>{mod.usePageLoader(pageId)}</span>;
}

async function show(pageId: string) {
  await act(async () => root.render(<Probe pageId={pageId} />));
}

async function lose(pageId: string) {
  await act(async () => {
    window.dispatchEvent(new CustomEvent('nc:page-access-lost', { detail: pageId }));
  });
}

beforeEach(async () => {
  // fresh records store and page-loader caches for every test
  vi.resetModules();
  mod = await import('./usePageLoader.ts');
  const { records } = await import('../../lib/store/records.ts');
  server.readable = new Set(['p1', 'p3']);
  records.mergeServer('block', 'p1', { id: 'p1', version: 1, type: 'page' } as any, 'editor');
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  await show('p1');
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
});

describe('usePageLoader', () => {
  it('turns into lost when access to the open page is lost', async () => {
    expect(host.textContent).toBe('ok');
    await lose('p1');
    expect(host.textContent).toBe('lost');
  });

  it('ignores another page losing access', async () => {
    await lose('p2');
    expect(host.textContent).toBe('ok');
  });

  it('goes back to normal when another page opens', async () => {
    await lose('p1');
    await show('p3');
    expect(host.textContent).toBe('ok');
  });

  it('stays lost when the page is opened again without access, despite the cached records', async () => {
    server.readable.delete('p1');
    await lose('p1');
    await show('p3');
    await show('p1');
    expect(host.textContent).toBe('lost');
  });

  it('comes back when a load returns the page again (access regained)', async () => {
    await lose('p1');
    await act(async () => { await mod.loadPage('p1', true); });
    expect(host.textContent).toBe('ok');
  });
});
