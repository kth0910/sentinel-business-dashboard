import { beforeAll, describe, expect, it } from 'vitest';
import * as account from './accountFeatures.ts';
import * as admin from './adminFeatures.ts';

// jsdom에는 matchMedia가 없는데 화면 저장소가 불러올 때 읽는다. 스텁을 둔 뒤 앱 모듈을 불러온다.
let searchIndex: typeof import('./searchIndex.ts');
let modal: typeof import('./SettingsModal.tsx');
beforeAll(async () => {
  window.matchMedia ??= ((query: string) => ({ matches: false, media: query, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {}, dispatchEvent: () => false, onchange: null })) as typeof window.matchMedia;
  searchIndex = await import('./searchIndex.ts');
  modal = await import('./SettingsModal.tsx');
});

const sources = import.meta.glob(['../../**/*.{ts,tsx}', '!../../**/*.test.{ts,tsx}'], { query: '?raw', import: 'default', eager: true }) as Record<string, string>;
// glob 키는 이 파일(src/features/settings) 기준 상대 경로다. src 기준 경로로 바꿔 찾는다.
const bySrcPath = Object.fromEntries(Object.entries(sources).map(([key, text]) => [new URL(key, 'http://x/src/features/settings/').pathname.replace('/src/', ''), text]));
const source = (path: string) => bySrcPath[path] ?? '';

// 각 진입점 파일은 해당 상수로 막는다(코드는 지우지 않는다).
const GATED: [string, string][] = [
  ['features/settings/sections/account.tsx', 'PASSKEYS_ENABLED'],
  ['features/settings/sections/account.tsx', 'TWO_STEP_ENABLED'],
  ['features/settings/sections/account.tsx', 'SECONDARY_EMAILS_ENABLED'],
  ['features/settings/sections/account.tsx', 'REMOVE_PASSWORD_ENABLED'],
  ['features/settings/sections/account.tsx', 'ADD_PASSWORD_ENABLED'],
  ['features/settings/sections/account.tsx', 'ACCOUNT_DELETION_ENABLED'],
  ['features/settings/sections/workspace.tsx', 'WORKSPACE_DELETION_ENABLED'],
  ['features/settings/sections/account.tsx', 'SUPPORT_ACCESS_ENABLED'],
  ['features/settings/sections/workspace.tsx', 'SUPPORT_ACCESS_ENABLED'],
  ['features/settings/sections/workspace.tsx', 'WORKSPACE_EXPORT_ENABLED'],
  ['features/settings/sections/workspace.tsx', 'RETAINED_PAGES_ENABLED'],
  ['features/auth/OnboardingPage.tsx', 'ADD_PASSWORD_ENABLED'],
  ['features/shell/sidebar/WorkspaceMenu.tsx', 'MULTI_ACCOUNT_ENABLED'],
  ['features/shell/access/NoAccessPage.tsx', 'MULTI_ACCOUNT_ENABLED'],
  ['features/settings/SettingsModal.tsx', 'ADMIN_TOOLS_ENABLED'],
  ['features/settings/SettingsModal.tsx', 'DEVELOPER_CONNECTIONS_ENABLED'],
  ['features/settings/searchIndex.ts', 'hiddenAdminSection'],
  ['features/page/PageMenu.tsx', 'DEVELOPER_CONNECTIONS_ENABLED'],
  ['features/database/chrome/RelationFeatures.tsx', 'DEVELOPER_CONNECTIONS_ENABLED'],
  ['features/developer/SidebarSection.tsx', 'DEVELOPER_CONNECTIONS_ENABLED'],
  ['features/shell/sidebar/Customize.tsx', 'DEVELOPER_CONNECTIONS_ENABLED'],
  ['features/settings/ui.tsx', 'PLANS_ENABLED'],
  ['features/settings/sections/workspace.tsx', 'PLANS_ENABLED'],
  ['features/settings/sections/workspace.tsx', 'UNENFORCED_SECURITY_ROWS'],
  ['features/shell/teamspaces.tsx', 'PLANS_ENABLED'],
  ['features/shell/sidebar/WorkspaceMenu.tsx', 'PLANS_ENABLED'],
  ['features/page/ExportDialog.tsx', 'PLANS_ENABLED'],
  ['features/database/properties/PropertyMenus.tsx', 'PLANS_ENABLED'],
  ['features/settings/sections/notifications.tsx', 'STUB_FEATURES_ENABLED'],
  ['features/settings/sections/accountSecurity.tsx', 'STUB_FEATURES_ENABLED'],
  ['features/shell/sidebar/Sections.tsx', 'STUB_FEATURES_ENABLED'],
  ['features/shell/sidebar/Customize.tsx', 'STUB_FEATURES_ENABLED'],
  ['features/home/MeetingsPage.tsx', 'STUB_FEATURES_ENABLED'],
  ['features/database/views/calendar/CalendarView.view.tsx', 'STUB_FEATURES_ENABLED'],
  ['features/database/views/timeline/TimelineView.view.tsx', 'STUB_FEATURES_ENABLED'],
  ['features/shell/Topbar.tsx', 'STUB_FEATURES_ENABLED'],
  ['features/database/chrome/Toolbar.tsx', 'STUB_FEATURES_ENABLED'],
];

const FULL_ACCESS = { admin: true, owner: true, enterprise: true };

describe('제외한 계정·관리자·개발자 기능 숨기기', () => {
  it('상수는 모두 꺼져 있다', () => {
    for (const v of [
      account.PASSKEYS_ENABLED, account.TWO_STEP_ENABLED, account.SECONDARY_EMAILS_ENABLED, account.REMOVE_PASSWORD_ENABLED,
      account.ADD_PASSWORD_ENABLED, account.MULTI_ACCOUNT_ENABLED, admin.ADMIN_TOOLS_ENABLED, admin.DEVELOPER_CONNECTIONS_ENABLED,
      account.ACCOUNT_DELETION_ENABLED, account.WORKSPACE_DELETION_ENABLED, account.WORKSPACE_EXPORT_ENABLED, admin.RETAINED_PAGES_ENABLED,
      account.SUPPORT_ACCESS_ENABLED,
      admin.PLANS_ENABLED, admin.SSO_ENABLED, admin.STUB_FEATURES_ENABLED,
    ]) expect(v).toBe(false);
  });

  it.each(GATED)('%s 는 %s 를 참조한다', (path, name) => {
    expect(bySrcPath[path], `${path} 소스를 찾지 못했다`).toBeTypeOf('string');
    expect(source(path)).toContain(name);
  });

  it('숨긴 설정 섹션은 주소로 열어도 계정 섹션으로 돌아간다', () => {
    for (const key of ['analytics', 'audit-log', 'content-search', 'connections', 'developers', 'audit', 'developer', 'workspace-analytics', 'plans', 'billing', 'upgrade', 'identity', 'mail-calendar']) {
      expect(modal.normalizeSettingsKey(key, FULL_ACCESS), key).toBe('account');
    }
    expect(modal.normalizeSettingsKey('general', FULL_ACCESS)).toBe('general');
    expect(modal.normalizeSettingsKey('requests', FULL_ACCESS)).toBe('requests');
    // 관리자가 아니면 요청 섹션 대신(원래는 요금제) 계정 섹션
    expect(modal.normalizeSettingsKey('requests', { admin: false, owner: false, enterprise: false })).toBe('account');
  });

  it('설정 검색에 숨긴 섹션과 계정 행이 없다', () => {
    const index = searchIndex.settingsIndex();
    expect(index.filter((h) => admin.ADMIN_TOOL_SECTIONS.includes(h.section) || admin.DEVELOPER_SECTIONS.includes(h.section))).toEqual([]);
    expect(index.filter((h) => h.section === 'account' && ['passkeys', 'two-step', 'emails'].includes(h.id ?? ''))).toEqual([]);
    // 키워드로 찾아도 나오지 않는다
    for (const q of ['webhook', 'mfa', 'authenticator', 'secondary', 'retained pages', 'developer mode']) {
      expect(searchIndex.searchSettings(q, () => true).filter((h) => h.section !== 'account' || h.id !== 'password'), q).toEqual([]);
    }
    // 남겨 둔 행은 그대로 있다
    for (const id of ['password', 'logout-all']) expect(index.some((h) => h.id === id), id).toBe(true);
    // 막은 삭제·전체 내보내기 행도 검색에 없다
    for (const id of ['delete-account', 'delete-workspace', 'export-content', 'purge-retention', 'support-access', 'workspace-support-access']) expect(index.some((h) => h.id === id), id).toBe(false);
    expect(searchIndex.searchSettings('support access', () => true)).toEqual([]);
    expect(searchIndex.searchSettings('sessions', () => true).some((h) => h.id === 'logout-all')).toBe(true);
  });

  it('요금제·업그레이드·SSO와 서버가 지키지 않는 보안 줄은 설정 검색에 없다', () => {
    const index = searchIndex.settingsIndex();
    expect(index.filter((h) => [...admin.PLAN_SECTIONS, ...admin.SSO_SECTIONS].includes(h.section))).toEqual([]);
    for (const id of admin.UNENFORCED_SECURITY_ROWS) expect(index.some((h) => h.id === id), id).toBe(false);
    for (const q of ['upgrade', 'saml', 'scim', 'billing']) expect(searchIndex.searchSettings(q, () => true), q).toEqual([]);
    // 서버가 지키는 보안 줄은 남는다
    for (const id of ['disable-move-to-space', 'disable-export', 'allow-guests', 'trash-retention', 'export-members']) expect(index.some((h) => h.id === id), id).toBe(true);
  });

  it('비밀번호가 없는 계정에는 사내 계정 안내를 보인다', () => {
    expect(account.COMPANY_PASSWORD_NOTICE).toBe('사내 계정의 비밀번호는 사내 시스템에서 바꿉니다.');
    expect(source('features/settings/sections/account.tsx')).toContain('COMPANY_PASSWORD_NOTICE');
  });

  it('제외 기능의 코드는 지워지지 않았다', () => {
    for (const path of ['features/settings/passkeys.tsx', 'features/shell/accounts.tsx', 'features/developer/PageConnections.tsx', 'features/settings/sections/connections.tsx']) {
      expect(bySrcPath[path], path).toBeTypeOf('string');
    }
  });
});
