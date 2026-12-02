// 엔터프라이즈 관리자 도구(분석·감사 로그·콘텐츠 검색)와 개발자 연결(통합·API 토큰·웹훅)은 서버에 만들지 않았다.
// 코드는 지우지 않고(AI_ENABLED처럼), 화면 입구에서 이 값으로 막는다.
export const ADMIN_TOOLS_ENABLED = false;
export const DEVELOPER_CONNECTIONS_ENABLED = false;
// 휴지통에서 영구 삭제한 페이지를 더 보관하는 기능(원본 retained_pages)은 만들지 않았다. 설정 › 보안 › 데이터 보존의 그 줄을 숨긴다.
export const RETAINED_PAGES_ENABLED = false;

/** ADMIN_TOOLS_ENABLED가 꺼져 있으면 설정에서 숨기는 섹션. */
export const ADMIN_TOOL_SECTIONS: readonly string[] = ['analytics', 'audit-log', 'content-search'];
/** DEVELOPER_CONNECTIONS_ENABLED가 꺼져 있으면 설정에서 숨기는 섹션. */
export const DEVELOPER_SECTIONS: readonly string[] = ['connections', 'developers'];

/** 설정 섹션 키가 꺼진 관리자·개발자 기능인가. */
export function hiddenAdminSection(key: string): boolean {
  return (!ADMIN_TOOLS_ENABLED && ADMIN_TOOL_SECTIONS.includes(key)) || (!DEVELOPER_CONNECTIONS_ENABLED && DEVELOPER_SECTIONS.includes(key));
}
