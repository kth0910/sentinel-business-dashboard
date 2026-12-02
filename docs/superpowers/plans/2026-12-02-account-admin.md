# 계정·세션·워크스페이스 삭제와 제외 기능 진입점 정리 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

> **진행자 메모(2026-12-02):** 병렬 작업(에이전트 `account-admin`, 워크트리 브랜치). 같은 시각에 공유 마무리, 기록·휴지통(영구 삭제 `deleteBlocksPermanently`), 가져오기·내보내기, 템플릿·자동화·위키가 따로 진행된다. 이 계획은 **새 Alembic 마이그레이션이 없다**(표를 새로 만들지 않는다).

**Goal:** 스펙 0.1 "AI를 빼고 litpage의 노션 기능은 모두" 중 화면이 부르지만 서버에 없는 계정·세션·워크스페이스 RPC를 만든다. 설정 › 계정의 기기 목록(세션 목록·다른 기기 로그아웃·세션 하나 끝내기), 비밀번호 바꾸기(로컬 비밀번호 계정만), 계정 삭제(미리 보기·삭제), 설정 › 일반의 워크스페이스 삭제. 그리고 제외 기능(패스키·2단계 인증·보조 이메일·비밀번호 지우기·여러 계정·엔터프라이즈 관리자 도구·개발자 연결)의 화면 진입점을 상수로 숨긴다.

**Architecture:** 새 패키지 `backend/app/account/`에 RPC를 둔다. `sessions.py`(원본 `workspace.ts` `getMySessions`·`logoutOtherSessions`·`revokeSession`), `password.py`(원본 `handlers.ts` `changePassword`와 `getAccountSecurity`), `deletion.py`(원본 `account.ts` `getAccountDeletionPreview`·`deleteAccount`, `workspace.ts` `deleteWorkspace`), `purge.py`(워크스페이스 데이터 영구 삭제). 세션 표(`sessions`)는 토큰 해시만 저장하므로 세션 ID는 원본처럼 토큰 SHA-256 앞 24자(= `token_hash[:24]`)다. 레코드 쓰기는 `ServerWrite`(멤버 떼어 내기, `lit_user` 익명화)이고, 레코드 줄 삭제는 같은 `ServerWrite` 트랜잭션(전역 쓰기 잠금) 안에서 `purge.py`가 SQL로 한다. `files`·`file_refs`는 `app.files` 패키지만 쓴다는 규칙대로 새 `backend/app/files/purge.py`가 지운다. 화면은 상수 파일 `features/settings/accountFeatures.ts`·`adminFeatures.ts`로 진입점만 막는다(코드는 지우지 않음, AI·`PUBLIC_WEB_ENABLED`와 같은 방식).

**Tech Stack:** Python 3.15, FastAPI, SQLAlchemy 2.0 async + psycopg 3, PostgreSQL 17, pytest. 화면은 React 19 + Vite(가져온 litpage 코드), vitest.

**Spec:** `docs/superpowers/specs/2026-11-25-daily-report-dashboard-design.md` 0장~0.3장(0.1 범위, 0.3 사내 로그인·자동 계정 생성·테스트 계정만 로컬 비밀번호).

**범위:** 원본 `apps/server/src/api/modules/account.ts`(`getAccountDeletionPreview`, `deleteAccount`), `handlers.ts`(`changePassword`), `workspace.ts`(`getMySessions`, `logoutOtherSessions`, `revokeSession`, `deleteWorkspace`, `deleteWorkspace()`·`detachMember()`), `multiAccount.ts`·`admin.ts`(만들지 않고 진입점만 숨김 — 결정 참고). 화면 호출부: `features/settings/sections/account.tsx`·`accountSecurity.tsx`·`workspace.tsx`·`admin.tsx`·`connections.tsx`·`features.tsx`, `features/settings/SettingsModal.tsx`·`searchIndex.ts`, `features/shell/accounts.tsx`·`sidebar/WorkspaceMenu.tsx`, `features/auth/OnboardingPage.tsx`, `features/page/PageMenu.tsx`, `features/database/chrome/RelationFeatures.tsx`, `features/developer/SidebarSection.tsx`.

## 이번 계획의 결정 [제안]

- **`warnings`는 RPC가 아니다.** 화면 RPC 이름을 정규식으로 뽑을 때 `agentsApi.ts`의 `api<{ … warnings: AgentDetail['warnings'] … }>('getAgentSharing', …)` 형 표시가 잘못 잡힌 것이다. 실제 호출은 `getAgentSharing`(AI 에이전트 공유, 0.1 결정으로 숨김)이라 만들지 않는다. 같은 이유로 `loaded`(`PageConnections.tsx`의 `Omit<Entry, 'loaded'>`)도 RPC가 아니다.
- **비밀번호 바꾸기는 "로컬 비밀번호로 실제로 로그인하는 계정"만 된다(원본과 다름).** 판단 `password_login_enabled(user)`: 비밀번호 해시가 있고, 인증 공급자가 `local`이거나 `company` 공급자에서 그 계정 이메일이 `LOCAL_LOGIN_EMAILS`에 있을 때. 사내 계정(비밀번호 없음)이 새 비밀번호를 "추가"하는 것도 막는다(원본은 비밀번호 없는 계정이 비밀번호를 만들 수 있음) — 사내 로그인만 쓰는 계정에 로컬 비밀번호가 생기면 로그인 수단이 둘이 된다. 거절은 400 `사내 계정의 비밀번호는 사내 시스템에서 바꿉니다.`. 현재 비밀번호 확인은 원본처럼 필수, 틀리면 401 `현재 비밀번호가 올바르지 않습니다.`, 규칙은 원본 `passwordProblem`(8자 이상, 256자 이하, 서로 다른 글자 4개, 15자 미만이면 글자와 숫자)을 한국어로. 확인 시도는 사람마다 15분에 10번(원본 `pw-check` 한도, 메모리). 바꾸면 **다른 세션을 모두 끝낸다**(원본은 그대로 둠 — 비밀번호를 바꾸는 흔한 이유가 유출이라서). `getAccountSecurity.hasPassword`도 같은 판단으로 돌려줘 화면은 사내 계정에 "비밀번호 추가" 버튼 대신 안내를 보인다.
- **세션 목록은 원본 모양 그대로(`{sessions: [{id, createdTime, current}]}`).** 만료된 세션은 빼고 최근 것부터. `revokeSession`이 현재 세션을 가리키면 400(원본과 같음, 한국어). 끝낸 세션의 열린 실시간 연결은 닫는다(검토 반영: 원본 `endUserSessions`를 허브 `end_sessions`로 옮김 — 연결마다 세션 토큰 해시를 기억하고, 세션 하나 끝내기·다른 기기 로그아웃·비밀번호 바꾸기·계정 삭제 때 그 연결을 닫는다. 공용 `realtime/hub.py`·`endpoint.py`를 조금 고침).
- **여러 계정(한 브라우저 여러 계정: `switchAccount`·`beginAddAccount`·`removeAccount`·`logoutAllAccounts`)은 만들지 않고 진입점을 숨긴다.** 이유: 사내 로그인에서 계정은 사내 아이디 하나 = 사람 한 명이라 한 사람이 쓸 두 번째 계정이 없다(테스트 계정 두 개는 개발용). 같은 브라우저에 다른 사람 세션을 쌓아 두는 것은 공용 PC에서 남의 계정으로 바뀌는 위험만 늘린다. 쿠키를 읽으려면 공용 `RpcContext`·`router.py`도 바꿔야 한다. `getAccounts`는 지금처럼 현재 계정 하나만 돌려주므로 "다른 계정" 목록은 비고, 화면은 `MULTI_ACCOUNT_ENABLED = false`로 "계정 추가" 줄을 숨긴다.
- **계정 삭제 — 원본 흐름(이메일 입력, 유일 소유자 워크스페이스 함께 삭제·확인 목록 `confirmWorkspaceIds`, 나머지는 나가기)을 따르되 다음이 다르다.**
  - **`users` 줄을 지운다(세션도 함께).** 원본은 계정 줄을 남기고 프로필만 익명화한다. 이 저장소는 사내 로그인에 성공하면 계정이 없을 때 자동으로 만든다(0.3). 줄을 남기면 같은 사내 아이디로 다시 로그인했을 때 **옛 계정 ID가 되살아나** 다른 사람이 그 ID에 준 페이지 권한(게스트 공유 등)을 다시 얻는다. 줄을 지우면 다시 로그인한 사람은 **새 계정 ID**(워크스페이스 없음, 관리자가 다시 초대)를 받는다. `lit_user` 레코드는 남겨 익명화한다(이름 `삭제된 사용자`, 이메일·사진·이름 조각 비움, `deleted_time`): 옛 페이지·댓글의 작성자 표시가 깨지지 않게.
  - 그 사람의 **알림·방문 기록·팔로우 레코드**(`notification`·`page_visit`·`follow`, 본인만 보는 것), `user_root`·`user_settings`·본인 `space_view`, **처리 전 접근 요청**(`access_requests`, 요청자)을 지운다. 계정 레코드(`lit_user` 포함)의 파일 참조도 지우고 참조가 남지 않은 파일(프로필 사진 등)은 줄과 디스크 파일을 지운다(검토 반영: 익명화한 `lit_user`의 옛 사진 참조가 남으면 누구나 계속 받을 수 있었다).
  - 지울 워크스페이스는 원본처럼 `user_root.space_views`가 아니라 공간 권한 목록(`space.permissions`)에서 찾는다(space_view가 어긋나도 권한이 남지 않게). 같은 사람의 소유자 줄이 중복돼도 유일 소유자로 본다. 다른 사람 페이지에 남은 그 사람의 `user_permission`은 원본처럼 남긴다(계정 ID가 다시 쓰이지 않아 아무 권한도 주지 않는다. 공유 메뉴에는 `삭제된 사용자`로 보임).
  - **기본 워크스페이스(`DEFAULT_SPACE_ID`)를 지우게 되는 계정 삭제는 거절한다**(아래 워크스페이스 삭제 결정과 같은 이유).
  - 2단계 인증·패스키·보조 이메일이 없으므로 미리 보기의 `mfa`는 늘 거짓, `factors`는 빈 목록이다. 확인 안 된 워크스페이스가 있으면 원본처럼 409(새 오류 클래스 `ConflictError`를 `account` 패키지 안에 둔다 — 공용 `errors.py`는 건드리지 않음).
- **워크스페이스 삭제는 데이터를 영구히 지운다(원본과 다름).** 원본은 공간 레코드에 `deleted_time`을 적고 멤버만 떼어 내 데이터가 DB에 남는다(게스트 권한이 남은 페이지는 계속 열림). 화면 문구는 "모든 페이지와 파일이 영구히 삭제됩니다"이고, 이 시스템은 사내 데이터라 화면 약속대로 지운다. 순서(전역 쓰기 잠금 한 번, 한 트랜잭션): 소유자 확인과 이름 확인(원본처럼 서버도 `confirmName`을 검사) → 멤버를 모두 떼어 냄(`detach_member`: 공간 권한, `space_view` 죽이기, `user_root` 정리, 팀 멤버십 — 열린 화면에 사이드바 변경이 방송됨) → 그 공간의 줄 삭제: `file_refs`(그 공간 레코드의 참조), `search_index`, `block_links`, `team_invite_links`, `auto_increment_counters`, `access_requests`, `changes`, 마지막으로 `records`(공간 레코드 포함, 표마다 `tbl`·`space_id` 색인으로). 커밋 뒤 그 공간에 올린 파일 중 **참조가 하나도 남지 않은 것**의 `files` 줄과 디스크 파일을 지운다(다른 워크스페이스에 붙여 넣어 참조가 남은 파일은 남김). 실패한 디스크 삭제는 `files-gc`가 나중에 지운다. 내보내기 결과(`private` 파일)는 올린 사람의 내려받기라 남긴다(지우기 전 백업). `files.space_id`에 색인이 없어 공간을 지울 때 `files` 표를 한 번 훑는다(드문 작업, 마이그레이션을 피함).
  - **기본 워크스페이스(`DEFAULT_SPACE_ID`)는 지울 수 없다**(400 `기본 워크스페이스는 지울 수 없습니다. 서버 설정 DEFAULT_SPACE_ID를 먼저 바꾸세요.`). 새 사내 계정이 자동으로 들어가는 회사 공용 공간이라 소유자 한 명의 실수로 전부 사라지면 안 된다.
  - 예약 작업(`scheduled_jobs`의 리마인더)과 `reminder_log`는 지우지 않는다: 실행 때 블록이 없으면 건너뛴다(기존 동작).
- **`checkSpaceDomain`은 만들지 않는다.** 화면에서 부르는 곳이 설정 › 공개 페이지 › 도메인(`DomainBody`)뿐이고 그 섹션은 `PUBLIC_WEB_ENABLED = false`로 이미 숨겨져 있다(`setSpaceDomain`도 같음).
- **관리자 도구(`admin.ts`: 분석·감사 로그·콘텐츠 검색·관리자 페이지 권한)는 만들지 않고 설정 메뉴에서 숨긴다(`ADMIN_TOOLS_ENABLED = false`).** 세 화면 모두 `plan_type === 'enterprise'`일 때만 내용을 불러오고, 이 저장소의 워크스페이스는 모두 `plus`라 지금은 "엔터프라이즈로 업그레이드" 안내만 보인다. 그 안내의 버튼은 서버에 없는 `changePlan`·`requestUpgrade`를 부른다. 감사 기록(`audit()`)은 이전 계획들이 옮기지 않기로 했고, 최소한의 감사 표를 만들려면 모든 쓰기 경로에 기록을 넣어야 해서 이번 범위를 넘는다 → 메뉴를 숨기고 사용자 확인으로 남긴다. `getWorkspaceConnections`·`removeWorkspaceConnection`은 개발자 연결이라 제외.
- **제외 기능 진입점을 상수로 숨긴다(코드는 지우지 않음).**
  - `accountFeatures.ts`: `PASSKEYS_ENABLED`(설정 › 계정의 패스키 줄·안내), `TWO_STEP_ENABLED`(2단계 인증 줄), `SECONDARY_EMAILS_ENABLED`(이메일 관리 버튼, 이메일 줄은 주소만), `REMOVE_PASSWORD_ENABLED`(비밀번호 지우기 버튼), `ADD_PASSWORD_ENABLED`(비밀번호가 없는 계정의 "비밀번호 추가" 버튼, 첫 로그인 화면의 "비밀번호 설정(선택)"), `MULTI_ACCOUNT_ENABLED`(워크스페이스 메뉴의 "계정 추가"와 다른 계정 목록). 모두 `false`.
  - `adminFeatures.ts`: `ADMIN_TOOLS_ENABLED`(설정의 분석·감사 로그·콘텐츠 검색), `DEVELOPER_CONNECTIONS_ENABLED`(설정의 연결·개발자 섹션, 페이지 ••• 메뉴와 데이터베이스 메뉴의 "연결", 개발자 사이드바). 모두 `false`. 설정 검색 결과에서도 빠진다.
  - AI·에이전트·MCP 진입점은 이미 `AI_ENABLED`로 막혀 있음을 확인만 한다(설정의 AI·회의록·MCP 섹션).

## Global Constraints

- 화면에 새로 보이는 문구와 서버 오류 메시지는 모두 한국어. 제품 이름 `CoolNotion!`, 제목 없는 페이지 `제목 없음`.
- 새 Python 패키지를 넣지 않는다. 항상 `python -m` 형식: 백엔드 테스트 `uv run --directory backend python -m pytest -q -p no:cacheprovider [tests/test_x.py]`, 화면 `pnpm --dir frontend/apps/web test`·`typecheck`.
- 테스트 DB는 이 에이전트 전용 임시 클러스터(포트 55445): `TEST_DATABASE_URL=postgresql+psycopg://postgres@127.0.0.1:55445/sentinel_test`, `DATABASE_URL=…/sentinel_dev`.
- 사람은 계정 ID(`users.id` = `lit_user` ID)로 구분한다. 어떤 경로도 계정을 새로 만들지 않는다.
- 레코드 쓰기는 `ServerWrite`로(이번 RPC는 모두 서버가 다른 사람 레코드를 바꾸거나 본인 계정 레코드를 정리하는 쓰기). RPC 처리 함수에서 `put_record`·`seed.save`를 직접 부르지 않는다. 레코드 줄 삭제는 `app/account/purge.py`만, `files`·`file_refs` 삭제는 `app/files/purge.py`만 한다. 모두 출처 없이 방송한다.
- 권한은 서버가 확인한다: 워크스페이스 삭제는 그 공간의 `owner`만, 계정 삭제·비밀번호·세션은 본인만. 되돌릴 수 없는 작업은 서버도 확인 입력(이메일·워크스페이스 이름·확인한 워크스페이스 목록)을 검사한다.
- 오류는 기존 클래스(`UnauthorizedError`, `ValidationError`, `PermissionDenied`, `NotFoundError`, `RateLimitedError`)와 이 패키지의 `ConflictError`(409).
- 비밀번호·토큰 값은 코드·문서·로그에 적지 않는다. 세션 토큰은 응답에 넣지 않는다(ID는 해시 앞 24자).
- 임시 파일은 커밋하지 않는다. `git add`는 경로를 하나씩.
- 테스트 도우미: `tests/members_fixtures.py`(`call`, `as_user`, `add_now`, 픽스처 `mws`·`hooks`), `tests/db_fixtures.py`(`create_database`, `set_fields`, `private_page`), `tests/file_fixtures.py`(`upload_dir`, `upload`, `files_url`), `tests/test_apply_changes.py`(`op`·`tx`·`apply`).

## Review Focus

- **남의 세션·계정을 건드리는 길**: 다른 사람 세션 ID로 `revokeSession`을 불러 끝낼 수 있으면 안 되고, 세션 목록에 토큰이 실리면 안 된다 → Task 1 `test_revoke_other_users_session_404`, `test_sessions_list_shape`.
- **사내 계정에 로컬 비밀번호가 생기는 길**: 사내 계정·`LOCAL_LOGIN_EMAILS` 밖 계정은 `changePassword`로 비밀번호를 만들거나 바꿀 수 없어야 한다 → Task 2 `test_company_account_cannot_set_password`.
- **워크스페이스를 지울 권한**: 소유자가 아닌 멤버·관리자, 이름을 틀린 요청, 기본 워크스페이스는 거절. 지운 뒤 다른 워크스페이스의 레코드·파일·색인은 그대로 → Task 3 `test_delete_workspace_rules`, `test_delete_workspace_purges_only_that_space`.
- **지운 뒤 남는 접근**: 지운 공간의 페이지가 게스트 권한이나 파일 주소로 열리면 안 되고, 지운 계정의 사내 아이디로 다시 로그인하면 새 계정 ID여야 한다 → Task 3 `test_guest_loses_access_after_delete`, Task 4 `test_relogin_gets_new_account`.
- **느린 질의**: 공간 삭제의 `records`·`changes`·`search_index` 삭제는 색인을 탄다(`file_refs`는 `records`와 이어서 `(tbl, record_id)` 색인).

---

### Task 1: 세션 목록·다른 기기 로그아웃·세션 하나 끝내기

**Files:**
- Create: `backend/app/account/__init__.py`, `backend/app/account/common.py`(로그인 확인·`ConflictError`), `backend/app/account/sessions.py`
- Modify: `backend/app/records/handlers.py`(임시 `getMySessions`·`getAccountSecurity`를 지움 — Task 2에서 옮김), `backend/app/main.py`(`import app.account.sessions` 등)
- Test: `backend/tests/test_account_sessions.py`

**Interfaces:**
- `getMySessions` → `{sessions: [{id, createdTime, current}]}` (만료 제외, 최근 것부터, 최대 200개)
- `logoutOtherSessions` → `{count}` (현재 토큰 말고 그 사람 세션 모두)
- `revokeSession {id}` → `{}`; 없거나 남의 것 404 `세션을 찾을 수 없습니다.`, 현재 세션 400 `지금 쓰는 세션은 로그아웃으로 끝내세요.`

- [ ] Step 1: 실패하는 테스트 — 세 번 로그인한 세션(쿠키를 바꿔 끼움), 목록 모양·현재 표시·토큰 없음, 다른 기기 로그아웃 뒤 그 쿠키로 `loadAccountData` 401·현재 쿠키는 200, 세션 하나 끝내기, 남의 세션 404, 현재 세션 400, 로그인 안 함 401
- [ ] Step 2: 실패 확인 → Step 3: 구현 → Step 4: 통과 확인 → Step 5: 커밋 `feat: 기기 목록과 다른 기기 로그아웃`

### Task 2: 비밀번호 바꾸기(로컬 비밀번호 계정만)와 계정 보안 정보

**Files:**
- Create: `backend/app/account/password.py`
- Test: `backend/tests/test_account_password.py`

**Interfaces:**
- `password_login_enabled(user, settings) -> bool`
- `getAccountSecurity` → 원본 모양, `hasPassword = password_login_enabled`
- `changePassword {password, currentPassword}` → `{}`; 규칙 위반 400, 비밀번호 로그인이 아닌 계정 400, 현재 비밀번호 틀림 401, 15분 10번 넘으면 429. 성공하면 다른 세션 삭제

- [ ] Step 1: 실패하는 테스트 — 로컬 계정 바꾸기 성공(새 비밀번호로 로그인, 옛 비밀번호 실패, 다른 세션 끝남), 현재 비밀번호 틀림 401, 규칙 위반 400 네 가지, 사내 계정(`auth_source="company"`, 비밀번호 없음)·`company` 공급자에서 `LOCAL_LOGIN_EMAILS` 밖 로컬 계정 400, 그 계정들의 `getAccountSecurity.hasPassword` 거짓, 시도 한도 429
- [ ] Step 2~4 → Step 5: 커밋 `feat: 로컬 비밀번호 계정의 비밀번호 바꾸기`

### Task 3: 워크스페이스 영구 삭제

**Files:**
- Create: `backend/app/account/purge.py`(`purge_space(w, space_id)`), `backend/app/account/deletion.py`(`deleteWorkspace`), `backend/app/files/purge.py`(`delete_space_refs`, `delete_unreferenced_space_files`)
- Test: `backend/tests/test_delete_workspace.py`

**Interfaces:**
- `deleteWorkspace {spaceId, confirmName}` → `{}`; 소유자 아님 403, 이름 다름 400 `워크스페이스 이름이 일치하지 않습니다.`, 기본 워크스페이스 400, 없음 404

- [ ] Step 1: 실패하는 테스트 — 규칙(멤버·멤버 관리자 403, 이름 틀림 400, 기본 공간 400), 지우면 그 공간의 블록·데이터베이스·댓글·알림·방문 기록·색인·백링크·접근 요청·팀 초대 링크·자동 번호·변경 로그가 없고 다른 공간 것은 그대로, 멤버의 `user_root.space_views`에서 빠지고 `loadAccountData`에 안 나옴, 게스트가 공유받은 페이지를 못 엶, 그 공간에 올린 파일은 지워지고(디스크 포함) 다른 공간에 참조가 남은 파일은 남음, 방송에 멤버의 `space_view`(죽음)가 감
- [ ] Step 2~4 → Step 5: 커밋 `feat: 워크스페이스 영구 삭제`

### Task 4: 계정 삭제 미리 보기와 계정 삭제

**Files:**
- Modify: `backend/app/account/deletion.py`
- Test: `backend/tests/test_delete_account.py`

**Interfaces:**
- `getAccountDeletionPreview` → `{toDelete: [{id, name, icon, otherMembers}], toLeave: [{id, name, icon}], affectedMembers, mfa: false, hasPassword, factors: []}`
- `deleteAccount {email, confirmWorkspaceIds}` → `{deletedWorkspaces}`; 이메일 다름 400 `확인하려면 이메일 주소를 입력하세요.`, 확인 안 된 공간 409, 기본 공간을 지우게 되면 400. 쿠키 지움

- [ ] Step 1: 실패하는 테스트 — 미리 보기 분류(혼자인 공간·유일 소유자 공간 = 삭제, 소유자가 둘인 공간 = 나가기), 409, 이메일 틀림 400, 삭제 뒤: 그 공간 삭제·다른 공간에서 빠짐·`users` 줄과 세션 없음·`lit_user` 익명화·알림/방문/팔로우·대기 요청 삭제·쿠키 지움, 같은 사내 아이디로 다시 로그인하면 새 계정 ID(사내 로그인 공급자 가짜로)
- [ ] Step 2~4 → Step 5: 커밋 `feat: 계정 삭제`

### Task 5: 제외 기능 화면 진입점 숨기기

**Files:**
- Create: `frontend/apps/web/src/features/settings/accountFeatures.ts`, `adminFeatures.ts`, `hiddenFeatures.test.ts`
- Modify: `features/settings/sections/account.tsx`, `features/settings/SettingsModal.tsx`, `features/settings/searchIndex.ts`, `features/shell/sidebar/WorkspaceMenu.tsx`, `features/auth/OnboardingPage.tsx`, `features/page/PageMenu.tsx`, `features/database/chrome/RelationFeatures.tsx`, `features/developer/SidebarSection.tsx`, `features/shell/access/NoAccessPage.tsx`(계정 바꾸기·추가 링크), `features/shell/sidebar/Customize.tsx`(섹션 추가의 Developer)

- [ ] Step 1: 실패하는 테스트(`publicWeb.test.ts`처럼 소스 문자열 검사 + 상수가 꺼져 있음 + `SettingsModal`의 `normalizeSettingsKey`가 숨긴 섹션을 `account`/`general`로 돌림)
- [ ] Step 2~4(화면 테스트·typecheck) → Step 5: 커밋 `feat: 제외 기능의 설정·메뉴 진입점 숨기기`

### Task 6: 전체 테스트와 기록

- [ ] 백엔드 전체, 화면 테스트·typecheck, 세션 기록(스크래치 `log.md`)

---

## 사용자 확인

- **워크스페이스 삭제를 영구 삭제로 하는 것**(원본은 표시만 하고 데이터를 남김). 되살리기가 필요하면 원본처럼 표시만 하고 숨기는 쪽으로 바꾼다.
- **계정 삭제 뒤 같은 사내 아이디로 다시 로그인하면 새 계정이 되는 것**(옛 페이지 권한·워크스페이스는 돌아오지 않음). 원래 계정을 되살리길 원하면 `users` 줄을 남기고 로그인을 막는 표시를 따로 둬야 한다(마이그레이션 필요).
- **감사 로그·분석·콘텐츠 검색을 숨기는 것.** 필요하면 감사 기록 표와 기록 지점(권한·멤버·삭제 등)을 정하는 계획을 따로 세운다.
- **여러 계정 전환을 숨기는 것.**
- **비밀번호를 바꾸면 다른 기기 세션을 끝내는 것**(원본은 그대로 둠).
- **되돌릴 수 없는 삭제에 재인증을 두지 않은 것**(검토 지적). 원본처럼 이메일·워크스페이스 이름 입력만 확인한다. 로컬 계정은 현재 비밀번호, 사내 계정은 사내 로그인을 다시 받게 할지 정해야 한다.
- **워크스페이스 삭제가 전역 쓰기 잠금을 한 트랜잭션 동안 잡는 것.** 큰 워크스페이스면 그동안 모든 편집이 기다린다(멤버마다 `detach_member`).

## 다른 계획으로 넘긴 것

- **기록·휴지통:** 블록 영구 삭제(`deleteBlocksPermanently`)는 그쪽 계획이 만든다. 이 계획의 `purge_space`는 워크스페이스 전체만 지운다(공통 코드로 합칠지는 병합 때 판단).
- **엔터프라이즈(하지 않음):** 감사 로그(`getAuditLog`, `getAuditLogActors`, `downloadAuditLog`), 분석(`getWorkspaceAnalytics`, `exportWorkspaceAnalytics`), 콘텐츠 검색(`searchContentAsAdmin`, `adminContentSearchExport`, `adminGetPagePermissions`, `adminRemovePagePermission`), 최근 나간 사람의 개인 페이지 넘기기(`getRecentlyLeft`, `transferPrivatePages`), 요금제 바꾸기·업그레이드 요청(`changePlan`, `requestUpgrade` — 설정 › 요금제 화면에 버튼이 보이지만 이번 범위 밖, 남은 일).
- **하지 않음:** 여러 계정(`switchAccount`, `beginAddAccount`, `removeAccount`, `logoutAllAccounts`), 패스키·2단계 인증·보조 이메일·`removePassword`·`makeEmailPrimary`, `checkSpaceDomain`·`setSpaceDomain`(공개 사이트), 개발자 연결(`getWorkspaceConnections`, `removeWorkspaceConnection`, `dev*`).
- **남은 일:** 나간·지운 사람의 개인 페이지 처리. 다른 계획이 공간의 줄을 담는 새 표를 만들면 `app/account/purge.py`의 `purge_space`에도 지우는 줄을 더해야 한다(병합 때 확인). 사이드바 사용자 지정 › 섹션 추가 메뉴에 AI 섹션(채팅·에이전트·AI 회의록)이 아직 보인다(넣어도 `AI_ENABLED`로 숨겨짐, AI 쪽 계획에서 정리).
