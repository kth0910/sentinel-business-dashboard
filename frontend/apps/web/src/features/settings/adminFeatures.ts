// 엔터프라이즈 관리자 도구(분석·감사 로그·콘텐츠 검색)와 개발자 연결(통합·API 토큰·웹훅)은 서버에 만들지 않았다.
// 코드는 지우지 않고(AI_ENABLED처럼), 화면 입구에서 이 값으로 막는다.
export const ADMIN_TOOLS_ENABLED = false;
export const DEVELOPER_CONNECTIONS_ENABLED = false;
// 휴지통에서 영구 삭제한 페이지를 더 보관하는 기능(원본 retained_pages)은 만들지 않았다. 설정 › 보안 › 데이터 보존의 그 줄을 숨긴다.
export const RETAINED_PAGES_ENABLED = false;
// 요금제(레벨)와 업그레이드: 사내용이라 요금제가 없다. 요금제 살펴보기·결제 화면, 업그레이드 요청과 안내 문구를 숨긴다.
// 서버는 요금제를 검사하지 않으므로, 화면의 요금제 잠금 중 서버가 지키는 기능은 풀고 만들지 않은 기능은 숨긴다.
export const PLANS_ENABLED = false;
// SAML SSO·SCIM·도메인 인증(설정 › 신원 확인)은 만들지 않았다. 로그인은 사내 업무관리시스템으로 한다.
export const SSO_ENABLED = false;
// 화면에만 있고 서버가 지키지 않는 보안 설정 줄(워크스페이스 섹션 편집 막기, 게스트 초대 요청, 제한된 멤버 추가 권한).
export const UNENFORCED_SECURITY_ROWS: readonly string[] = ['disable-space-page-edits', 'guest-invite-requests', 'restricted-teamspaces', 'restricted-pages'];

// 서버에 없는 외부 연결(메일·캘린더 동기화, Discord·Teams 알림), 문자 인증, 마켓 내 프로필, 템플릿 사이드바 바로가기.
// 누르면 "이 빌드에서는 … 사용할 수 없습니다" 토스트만 뜨던 입구를 숨긴다.
export const STUB_FEATURES_ENABLED = false;

/** STUB_FEATURES_ENABLED가 꺼져 있으면 설정에서 숨기는 섹션. */
export const STUB_SECTIONS: readonly string[] = ['mail-calendar'];
/** ADMIN_TOOLS_ENABLED가 꺼져 있으면 설정에서 숨기는 섹션. */
export const ADMIN_TOOL_SECTIONS: readonly string[] = ['analytics', 'audit-log', 'content-search'];
/** DEVELOPER_CONNECTIONS_ENABLED가 꺼져 있으면 설정에서 숨기는 섹션. */
export const DEVELOPER_SECTIONS: readonly string[] = ['connections', 'developers'];
/** PLANS_ENABLED가 꺼져 있으면 숨기는 섹션. */
export const PLAN_SECTIONS: readonly string[] = ['plans', 'billing'];
/** SSO_ENABLED가 꺼져 있으면 숨기는 섹션. */
export const SSO_SECTIONS: readonly string[] = ['identity'];

/** 설정 섹션 키가 꺼진 관리자·개발자·요금제·SSO·미구현 연결 기능인가. */
export function hiddenAdminSection(key: string): boolean {
  return (!ADMIN_TOOLS_ENABLED && ADMIN_TOOL_SECTIONS.includes(key)) || (!DEVELOPER_CONNECTIONS_ENABLED && DEVELOPER_SECTIONS.includes(key))
    || (!PLANS_ENABLED && PLAN_SECTIONS.includes(key)) || (!SSO_ENABLED && SSO_SECTIONS.includes(key))
    || (!STUB_FEATURES_ENABLED && STUB_SECTIONS.includes(key));
}
