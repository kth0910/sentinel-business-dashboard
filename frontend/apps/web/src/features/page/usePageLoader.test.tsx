import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../../lib/api.ts', () => ({
  api: vi.fn(async (_name: string, { pageId }: { pageId: string }) => ({
    recordMap: { block: { [pageId]: { value: { id: pageId, version: 1, type: 'page' }, role: 'editor' } } },
  })),
}));

import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { records } from '../../lib/store/records.ts';
import { usePageLoader } from './usePageLoader.ts';

(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;

let host: HTMLDivElement;
let root: Root;

function Probe({ pageId }: { pageId: string }) {
  return <span>{usePageLoader(pageId)}</span>;
}

async function lose(pageId: string) {
  await act(async () => {
    window.dispatchEvent(new CustomEvent('nc:page-access-lost', { detail: pageId }));
  });
}

beforeEach(async () => {
  records.mergeServer('block', 'p1', { id: 'p1', version: 1, type: 'page' } as any, 'editor');
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  await act(async () => root.render(<Probe pageId="p1" />));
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
    await act(async () => root.render(<Probe pageId="p3" />));
    expect(host.textContent).toBe('ok');
  });
});
