import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.hoisted(() => {
  // jsdom has no matchMedia; the UI store reads it when it loads
  window.matchMedia ??= ((query: string) => ({
    matches: false, media: query, onchange: null,
    addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {}, dispatchEvent: () => false,
  })) as any;
});

import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { LoginPage } from './LoginPage.tsx';

(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;

let host: HTMLDivElement;
let root: Root;

function reply(body: unknown, status = 200) {
  return Promise.resolve(new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } }));
}

function called(fetch: ReturnType<typeof vi.fn>) {
  return fetch.mock.calls.map((c) => String((c as unknown[])[0]));
}

function typeInto(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!;
  setter.call(input, value);
  input.dispatchEvent(new Event('input', { bubbles: true }));
}

async function submit() {
  await act(async () => {
    host.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
  });
}

beforeEach(async () => {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  await act(async () => root.render(<LoginPage />));
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
});

describe('LoginPage', () => {
  it('shows only company id and password sign-in', () => {
    const text = host.textContent ?? '';
    expect(host.querySelectorAll('.nc-auth-provider')).toHaveLength(0);
    for (const word of ['Google', 'Apple', 'Microsoft', 'ChatGPT', 'SSO', '패스키', '가입']) expect(text).not.toContain(word);
    expect(host.querySelector('#login-id')).not.toBeNull();
  });

  it('asks for the password when the id has an account', async () => {
    const fetch = vi.fn(() => reply({ hasAccount: true, passwordSignIn: true, mustReverify: false }));
    vi.stubGlobal('fetch', fetch);
    act(() => typeInto(host.querySelector('#login-id')!, 'hong'));
    await submit();
    expect(called(fetch)).toContain('/api/rpc/checkSignInMethods');
    expect(host.querySelector('#password')).not.toBeNull();
    expect(host.querySelector('#code')).toBeNull();
  });

  it('says the account is not registered instead of sending a code', async () => {
    const fetch = vi.fn(() => reply({ hasAccount: false, passwordSignIn: false, mustReverify: false }));
    vi.stubGlobal('fetch', fetch);
    act(() => typeInto(host.querySelector('#login-id')!, 'ghost'));
    await submit();
    expect(called(fetch)).toContain('/api/rpc/checkSignInMethods');
    expect(called(fetch)).not.toContain('/api/rpc/sendSignInCode');
    expect(host.querySelector('[role="alert"]')?.textContent).toBe('등록되지 않은 계정입니다. 아이디를 확인하거나 관리자에게 문의해 주세요.');
    expect(host.querySelector('#password')).toBeNull();
  });

  it('labels the first field as the company id', () => {
    expect(host.querySelector('label[for="login-id"]')?.textContent).toBe('아이디');
    const input = host.querySelector<HTMLInputElement>('#login-id')!;
    expect(input.type).toBe('text');
    expect(document.getElementById(input.getAttribute('aria-describedby')!)?.textContent).toContain('회사 업무관리시스템 아이디');
    expect(host.textContent).toContain('Sentinel Workspace');
  });

  it('asks for an id instead of calling the server when the field is blank', async () => {
    const fetch = vi.fn(() => reply({}));
    vi.stubGlobal('fetch', fetch);
    act(() => typeInto(host.querySelector('#login-id')!, '   '));
    await submit();
    expect(fetch).not.toHaveBeenCalled();
    expect(host.querySelector('[role="alert"]')?.textContent).toBe('아이디를 입력해 주세요.');
  });

  it('sends the id in the email field and shows the server message on failure', async () => {
    const fetch = vi.fn((url: string) =>
      url.endsWith('/checkSignInMethods')
        ? reply({ hasAccount: true, passwordSignIn: true, mustReverify: false })
        : reply({ name: 'ServiceUnavailableError', message: '사내 로그인 서버에 연결할 수 없습니다. 잠시 뒤에 다시 시도해 주세요.' }, 503),
    );
    vi.stubGlobal('fetch', fetch);
    act(() => typeInto(host.querySelector('#login-id')!, ' hong '));
    await submit();
    act(() => typeInto(host.querySelector('#password')!, 'pw'));
    await submit();
    const signIn = fetch.mock.calls.find((c) => String((c as unknown[])[0]).endsWith('/signInWithEmail')) as unknown[];
    expect(JSON.parse(String((signIn[1] as RequestInit).body))).toEqual({ email: 'hong', password: 'pw' });
    expect(host.querySelector('[role="alert"]')?.textContent).toBe('사내 로그인 서버에 연결할 수 없습니다. 잠시 뒤에 다시 시도해 주세요.');
  });
});
