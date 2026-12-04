// Sentinel Workspace는 사내 로그인을 쓰고, 로컬 비밀번호는 테스트 계정만 쓴다. 그래서 아래 계정 기능은 서버에 만들지 않았다.
// 코드는 지우지 않고(AI_ENABLED처럼), 화면 입구에서 이 값으로 막는다.
export const PASSKEYS_ENABLED = false; // 설정 › 계정의 패스키 줄과 안내
export const TWO_STEP_ENABLED = false; // 2단계 인증 줄
export const SECONDARY_EMAILS_ENABLED = false; // 이메일 관리(보조 이메일·대표 이메일 바꾸기) 버튼
export const REMOVE_PASSWORD_ENABLED = false; // 비밀번호 지우기 버튼
export const ADD_PASSWORD_ENABLED = false; // 비밀번호가 없는 계정(사내 계정)의 비밀번호 만들기, 첫 로그인 화면의 비밀번호 설정
export const MULTI_ACCOUNT_ENABLED = false; // 한 브라우저 여러 계정(워크스페이스 메뉴의 계정 추가·다른 계정 목록)
// 사용자 결정(2026-12-03): 사내 계정과 연동되므로 계정·워크스페이스 삭제는 막고, 워크스페이스 전체 내보내기는 아무도 못 하게
// 한다. 서버도 거절한다(deleteAccount·deleteWorkspace·exportWorkspace).
export const ACCOUNT_DELETION_ENABLED = false; // 설정 › 계정의 계정 삭제 줄
export const WORKSPACE_DELETION_ENABLED = false; // 설정 › 일반의 워크스페이스 삭제 줄
export const WORKSPACE_EXPORT_ENABLED = false; // 설정 › 일반의 워크스페이스 콘텐츠 내보내기 줄
// 사용자 결정(2026-12-03): 지원팀이 없으므로 지원팀 액세스를 숨긴다(설정 › 계정의 지원팀 액세스, 보안의 워크스페이스 지원팀 열기).
export const SUPPORT_ACCESS_ENABLED = false;

/** 비밀번호 로그인이 아닌 계정(사내 계정)에 보이는 안내. 서버 changePassword의 거절 문구와 같다. */
export const COMPANY_PASSWORD_NOTICE = '사내 계정의 비밀번호는 사내 시스템에서 바꿉니다.';
