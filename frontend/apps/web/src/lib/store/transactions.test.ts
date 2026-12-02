import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.hoisted(() => {
  // jsdom has no matchMedia; the UI store reads it when it loads
  window.matchMedia ??= ((query: string) => ({
    matches: false, media: query, onchange: null,
    addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {}, dispatchEvent: () => false,
  })) as any;
});

vi.mock('../api.ts', async () => {
  const actual = await vi.importActual<typeof import('../api.ts')>('../api.ts');
  return { ...actual, api: vi.fn() };
});

import { api, ApiError } from '../api.ts';
import { transactions, Tx } from './transactions.ts';
import { useUI } from './ui.ts';

function commitOne() {
  const tx = new Tx('s1', 'test');
  tx.ops.push({ pointer: { table: 'block', id: 'b1', spaceId: 's1' }, path: [], command: 'set', args: { id: 'b1' } } as any);
  transactions.commit(tx);
  return tx;
}

beforeEach(() => {
  useUI.setState({ toasts: [] });
  vi.mocked(api).mockReset();
});

describe('rejected saves', () => {
  it('403 shows the server message, or a permission fallback when it is empty', async () => {
    vi.mocked(api).mockRejectedValue(new ApiError(403, 'PermissionError', '읽을 수 없는 파일은 넣을 수 없습니다.'));
    commitOne();
    await transactions.flush();
    vi.mocked(api).mockRejectedValue(new ApiError(403, 'PermissionError', ''));
    commitOne();
    await transactions.flush();
    expect(useUI.getState().toasts.map((t) => t.message)).toEqual(['읽을 수 없는 파일은 넣을 수 없습니다.', '이 페이지를 편집할 권한이 없습니다.']);
  });

  it('413 shows the server message, or a fallback when it is empty', async () => {
    vi.mocked(api).mockRejectedValue(new ApiError(413, 'ValidationError', '한 번에 저장할 수 있는 양을 넘었습니다.'));
    commitOne();
    await transactions.flush();
    vi.mocked(api).mockRejectedValue(new ApiError(400, 'ValidationError', ''));
    commitOne();
    await transactions.flush();
    expect(useUI.getState().toasts.map((t) => t.message)).toEqual(['한 번에 저장할 수 있는 양을 넘었습니다.', '변경 내용을 저장하지 못했습니다.']);
  });
});

describe('settled', () => {
  it('answers true when the server accepts the transaction and false when it rejects it', async () => {
    vi.mocked(api).mockResolvedValue({ recordMap: {} });
    const ok = commitOne();
    const accepted = transactions.settled(ok.id);
    await transactions.flush();
    expect(await accepted).toBe(true);
    vi.mocked(api).mockRejectedValue(new ApiError(403, 'PermissionError', '전체 권한이 없으면 다른 사람의 접근이 넓어지는 곳으로 페이지를 옮길 수 없습니다.'));
    const bad = commitOne();
    const rejected = transactions.settled(bad.id);
    await transactions.flush();
    expect(await rejected).toBe(false);
    // already answered: nothing left to wait for
    expect(await transactions.settled(ok.id)).toBe(true);
  });
});
