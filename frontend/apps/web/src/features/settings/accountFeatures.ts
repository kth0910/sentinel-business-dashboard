// CoolNotion!은 사내 로그인을 쓰고, 로컬 비밀번호는 테스트 계정만 쓴다. 그래서 아래 계정 기능은 서버에 만들지 않았다.
// 코드는 지우지 않고(AI_ENABLED처럼), 화면 입구에서 이 값으로 막는다.
export const PASSKEYS_ENABLED = false; // 설정 › 계정의 패스키 줄과 안내
export const TWO_STEP_ENABLED = false; // 2단계 인증 줄
export const SECONDARY_EMAILS_ENABLED = false; // 이메일 관리(보조 이메일·대표 이메일 바꾸기) 버튼
export const REMOVE_PASSWORD_ENABLED = false; // 비밀번호 지우기 버튼
export const ADD_PASSWORD_ENABLED = false; // 비밀번호가 없는 계정(사내 계정)의 비밀번호 만들기, 첫 로그인 화면의 비밀번호 설정
export const MULTI_ACCOUNT_ENABLED = false; // 한 브라우저 여러 계정(워크스페이스 메뉴의 계정 추가·다른 계정 목록)

/** 비밀번호 로그인이 아닌 계정(사내 계정)에 보이는 안내. 서버 changePassword의 거절 문구와 같다. */
export const COMPANY_PASSWORD_NOTICE = '사내 계정의 비밀번호는 사내 시스템에서 바꿉니다.';
