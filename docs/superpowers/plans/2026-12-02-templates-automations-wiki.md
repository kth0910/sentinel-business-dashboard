# 템플릿·위키·버튼·자동화·양식·라이브러리 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

> **진행자 메모(2026-12-02):** 스펙 0.1 "AI를 빼고 litpage의 노션 기능은 모두" 중 화면이 부르지만 서버에 없는 RPC 묶음. 같은 시각에 공유 마무리·기록·휴지통·가져오기·내보내기·계정·관리자 계획이 다른 워크트리에서 진행된다. 이 계획의 워크트리 브랜치 `worktree-agent-aa4e17e387972bc8e`, 임시 PostgreSQL 55444. 마이그레이션은 `0015_templates_automations.py`(revision `"0015_templates_automations"`, down_revision `"0012_file_refs"`) — 진행자가 병합할 때 순서를 다시 잇는다. 우선순위는 템플릿 → 위키 → 버튼·자동화 → 양식·라이브러리, 묶음마다 커밋.

**Goal:** 템플릿 갤러리(목록·미리 보기·추가·빈 페이지에 적용·빈 데이터베이스에 적용·추가 기록·평가), 위키(페이지 ↔ 위키, 위키 Home에 만든 페이지는 위키 페이지가 됨), 페이지 검증(검증·해제·만료 알림·소유자·검증된 페이지 목록), 데이터베이스 자동화(저장·지우기·복제·켜기/끄기·실행 기록, 이벤트 트리거·반복 트리거 실행), 반복 템플릿, 버튼의 서버 단계(알림 보내기), 로그인한 사람의 양식 응답, 라이브러리 페이지 정보를 원본처럼 동작하게 한다.

**Architecture:**
- 새 패키지 `backend/app/templates/`(`spec.py` 선언형 블록 → 레코드 빌더, `catalog.py` 한국어 템플릿 10개, `gallery.py` RPC). 갤러리는 **DB에 두지 않고** 코드에서 만든다. 미리 보기는 템플릿 ID로 정해지는 고정 ID(uuid5)로 레코드를 만들어 `reader` 역할로 보내고, 추가·적용은 새 ID로 다시 만들어 `apply_as_user`(guard 전체 검사)로 쓴다. 추가 기록·평가는 새 테이블 `template_adds`·`template_reviews`.
- 새 패키지 `backend/app/wiki/`(`wiki.py` RPC·Home 입양, `verify.py` 검증 RPC·만료 작업). 쓰기는 `apply_as_user`. 검증 값은 서버만 쓴다: guard에 원본 `verificationGuard.ts`(클라이언트 쓰기만)를 넣고, 클라이언트 쓰기 여부는 `applyChanges` 처리 함수가 켜는 `ContextVar`로 안다.
- 새 패키지 `backend/app/automations/`(`model.py` 입력 정리·검증, `values.py` 값 읽기·쓰기와 필터, `planner.py` 원본 `AutomationPlanner`의 데이터 단계, `recurrence.py` 다음 실행 시각, `engine.py` 실행·감지 창·반복 작업, `handlers.py` RPC). 자동화 레코드(테이블 `automation`, 이미 `records`에 등록됨)는 `ServerWrite`로만 쓰고, 실행의 데이터 쓰기는 **자동화를 만든 사람으로** `apply_transactions`(guard 전체 검사)를 거친다. 이벤트 감지는 `apply.py`의 저장 직전 단계에서 바뀐 행을 보고 예약 작업(`scheduled_jobs`)에 감지 창을 남긴다(서버를 다시 켜도 남음). 실행 기록은 새 테이블 `automation_runs`.
- 새 패키지 `backend/app/forms/`(`config.py` 원본 `shared/form`의 질문·검증·인코딩, `handlers.py` `getPublicForm`·`submitFormResponse`·`emailFormResponse` 안내 오류), `backend/app/library.py`(`getLibraryPageMeta`, `getLibraryMeetingNotes` 빈 목록).

**Tech Stack:** Python 3.15, FastAPI, SQLAlchemy 2.0 async + psycopg 3, PostgreSQL 17, pytest. 화면은 고치지 않는다(필요해지면 이 문서에 추가).

**Spec:** `docs/superpowers/specs/2026-11-25-daily-report-dashboard-design.md` 0장~0.3장(0.1 AI 제외 전부, 메일 발송 없음).

**범위:** 원본 `api/modules/templates.ts`(전부), `content/catalog.ts`·`content/spec.ts`(갤러리 부분), `api/modules/wiki.ts`(전부), `verificationGuard.ts`, `api/modules/automations.ts`(웹훅 빼고), `automations/engine.ts`(웹훅·복제 따라가기 빼고), 공유 코드 `shared/automation`(`runtime.ts` 데이터 단계, `triggers.ts`, `recurrence.ts`의 `nextOccurrence`, `validate.ts`, `buttons.ts`), `shared/database/filters.ts`의 저장 값 필터, `api/modules/forms.ts`(`getPublicForm`·`submitFormResponse`), `shared/form/index.ts`, `api/modules/library.ts`의 `getLibraryPageMeta`. 화면 호출부: `features/templates/*`, `features/page/wiki.tsx`·`verification.tsx`·`VerifiedPagesTable.tsx`, `features/database/automations/*`, `features/database/views/form/*`, `features/home/library/data.ts`, `features/shell/sidebar/Sections.tsx`.

## 이번 계획의 결정 [제안]

- **템플릿 갤러리는 DB에 저장하지 않는다(원본과 다름).** 원본은 멤버 없는 숨은 공간에 `public_permission` 읽기 권한으로 심는다. 이 저장소는 공유 계획에서 `public_permission`이 아무 권한도 주지 않게 했고(웹 게시 끔), 갤러리 블록을 읽을 수 없으면 `TreeCopier`·guard의 "읽을 수 있는 레코드만 가리키기" 검사가 복사를 막는다. 그래서 갤러리는 코드(`catalog.py`)에서 그때그때 만든다. 미리 보기는 템플릿 ID·경로로 정해지는 uuid5 ID라 같은 템플릿은 늘 같은 `pageId`이고, 레코드는 `reader` 역할, `space_id`는 고정 갤러리 공간 ID다. 템플릿 본문은 한국어로 옮긴다(제품이 한국어 고정). 만든 사람은 `CoolNotion!`.
- **`getTemplate`·`getAutomations` 임시 처리를 지운다.** `records/handlers.py`의 두 임시 함수를 지우고 새 모듈이 등록한다(공용 파일 수정).
- **템플릿 평가는 계정 이름을 기본 표시 이름으로 쓰고 모든 로그인 사용자에게 보인다(원본과 같음).** 이 서버의 사용자는 모두 사내 계정이다.
- **위키·검증은 원본 요금제 규칙을 따른다.** 위키 안의 페이지 검증은 모든 요금제, 그 밖의 페이지 검증·소유자 지정·설정 › 검증된 페이지는 `business`·`enterprise`만이다. 워크스페이스는 모두 `plus`로 만들므로 지금은 **위키 페이지 검증만** 쓸 수 있다(화면도 같은 규칙으로 막는다). 사용자 확인 필요.
- **검증 값은 서버만 쓴다(guard).** `applyChanges`(클라이언트)가 `format.page_verification`이나 검증 속성 값·`vr` 원자를 바꾸면 거절하고, 새로 만든 블록에서는 지운다(원본 `verificationGuard.ts`). 서버가 만드는 쓰기(`apply_as_user`)는 막지 않는다(원본의 `client=False`). 클라이언트 여부는 `app.records.guard.CLIENT_WRITE`(ContextVar)로 `applyChanges` 처리 함수만 켠다.
- **위키 Home에서 만든 새 페이지는 같은 호출 안에서 위키 페이지가 된다(원본은 커밋 뒤 따로).** `apply.py` 저장 직전 단계에서 부모가 위키 블록인 새 `page`를 위키 데이터 소스의 행으로 바꾸고 `Owner`를 만든 사람으로 채운다. 그 데이터베이스에 행을 더할 수 없는 사람(잠금·만들기 제한)이면 바꾸지 않는다.
- **자동화가 지원하는 것.** 트리거: 페이지 추가·아무 속성 편집·속성 편집(조건)·반복. 단계: 속성 편집, 페이지 추가(템플릿 포함), 페이지 편집(필터는 저장 값 필터만), 알림 보내기(받은 편지함). **웹훅·메일·Slack·에이전트 단계와 수식 값(∑ 수식, 변수 정의)은 서버가 지원하지 않는다**: 저장할 때 켜려고 하면 한국어 오류(`이 단계는 지원하지 않습니다.`, `수식 값은 자동화에서 아직 쓸 수 없습니다.`), `webhooksAllowed: false`. 수식 엔진을 Python으로 옮기지 않았기 때문이다. 버튼의 데이터 단계(변수 정의 포함)는 원본처럼 화면이 수식을 계산해 클릭한 사람 권한으로 `applyChanges` 한다.
- **필터는 저장 값 속성만(원본의 일부).** 페이지 편집 단계와 "보기의 페이지" 범위는 제목·텍스트·URL·이메일·전화·숫자·선택·다중 선택·상태·체크박스·사람·관계·날짜 속성의 연산자(원본 `evaluateOperator`)를 지원한다. 계산 속성(수식·롤업 등)이나 모르는 연산자가 든 필터는 저장 때 `이 필터는 자동화에서 아직 쓸 수 없습니다.`.
- **실행은 만든 사람의 권한(원본과 같음).** 실행할 때마다 만든 사람이 그 데이터베이스에 전체 권한이 있고 워크스페이스 멤버인지 다시 보고, 아니면 자동화를 멈추고 기록한다(권한을 잃은 뒤 계속 쓰지 못함). 데이터 쓰기는 만든 사람으로 `apply_transactions`(guard 전체 검사), 만든 사람이 열 수 없는 행은 건너뛴다. 알림 받는 사람은 그 페이지를 열 수 있는 사람만.
- **자동화가 자동화를 부르지 않는다(원본과 같음).** 실행 쓰기는 `ContextVar` `WRITE_SOURCE = "automation"`(반복 템플릿은 `"recurring_template"`)을 켜고 하고, 감지 단계는 그 쓰기를 무시한다. 한 단계가 바꾸는 페이지는 원본 `LIMITS.pagesPerAction` 1,000개, 단계 25개, 알림 받는 사람 20명.
- **감지 창은 예약 작업으로(원본은 메모리 타이머).** 원본처럼 페이지마다 첫 변경 전 값을 기준으로 약 3초 뒤 순변경을 본다(창 안에서 바뀌면 3초 미뤄지되 첫 변경 뒤 12초를 넘지 않음). 이 서버의 작업 실행기는 15초마다 돌아 실제로는 3~18초 뒤 실행된다. 작업 키 `automation-window:<페이지 ID>`. 서버를 다시 켜도 남는다.
- **실행 실패 알림은 원본처럼 자동화를 만든 사람에게 받은 편지함 알림(`automation`, `kind: "paused"`).** 오류 문구는 한국어.
- **복제한 데이터베이스는 자동화를 따라 가져가지 않는다(원본과 다름, 남은 일).** 원본 `copyAutomationsOfDuplicates`는 옮기지 않았다.
- **양식은 로그인한 사람만(원본과 다름).** "웹의 누구나"(`permission: "public"`) 양식도 "워크스페이스 멤버" 양식처럼 다룬다(로그인 없으면 `login`). 로그인 없는 응답은 받지 않는다. `emailFormResponse`는 400 `응답 사본 메일은 아직 보낼 수 없습니다.`(메일 연동 때 구현). 원본의 요청 횟수 제한(`hit`)·감사 기록은 옮기지 않는다(다른 계획들과 같음).
- **라이브러리 회의록(`getLibraryMeetingNotes`)은 빈 목록**(AI 회의록 제외).
- **서버가 새로 내는 오류 문구는 한국어.** guard 내부 거절 사유는 원본 영어 그대로.

## Global Constraints

- 공유 계획(`2026-12-01-sharing.md`)의 Global Constraints를 그대로 따른다. 특히: 새 Python 패키지 없음, `python -m` 형식, 레코드 쓰기는 `apply_as_user`(사용자 대신)·`ServerWrite`(서버가 다른 사람 레코드)·이번 계획의 자동화 실행(`apply_transactions` as 만든 사람)뿐, `RecordMapBuilder`, 기존 오류 클래스, 같은 워크스페이스 멤버가 아닌 사람에게 `email`을 보내지 않음.
- 테스트는 이 워크트리의 임시 DB(55444)로: `TEST_DATABASE_URL=postgresql+psycopg://postgres@127.0.0.1:55444/sentinel_test`, `DATABASE_URL=…/sentinel_dev`, `LIBPQ_DIR`(PostgreSQL 17 bin).
- 무거운 처리는 이벤트 루프를 막지 않는다: 한 번에 읽는 행·블록 수에 상한(갤러리 트리 4,000, 검증된 페이지 5,000, 자동화 대상 1,000).
- 공용 파일 수정은 최소: `main.py`(import), `records/handlers.py`(임시 처리 지움, `CLIENT_WRITE`), `records/guard.py`(검증 규칙), `records/apply.py`(저장 직전 단계 두 줄).

## Review Focus

- **권한 우회**: 자동화를 만든 사람이 권한을 잃은 뒤 실행이 그 권한을 쓰면 안 된다(`test_run_pauses_after_permission_loss`). 데이터베이스 편집 권한만 있는 사람이 자동화를 만들거나 바꾸면 안 된다(`test_save_requires_full_access`). 템플릿 추가·적용이 남의 페이지를 덮으면 안 된다(`test_apply_to_page_rules`, `test_apply_to_database_rules`). 클라이언트가 검증 값을 위조하면 안 된다(`test_client_cannot_forge_verification`).
- **다른 사람 데이터 노출**: 실행 기록·자동화 목록은 그 데이터베이스를 열 수 있는 사람만, 알림은 페이지를 열 수 있는 사람만, 검증된 페이지·라이브러리 정보는 읽을 수 있는 블록만, 양식의 멤버 목록은 멤버 이메일 규칙대로.
- **무한 반복·DoS**: 자동화 실행 쓰기가 다시 트리거하지 않음(`test_no_automation_loop`), 대상 1,000개 상한, 입력 크기 상한(자동화 300KB, 필터 50KB).
- **원본과 응답 모양**: 각 Task의 응답 키.

---

### Task 1: 템플릿 갤러리(`listTemplates`, `getTemplatePreview`, `getTemplate`, `getAddedTemplates`, `reviewTemplate`, `getTemplateReviews`, `applyTemplateToDatabase`)

**Files:**
- Create: `backend/app/templates/__init__.py`, `spec.py`, `catalog.py`, `gallery.py`
- Create: `backend/alembic/versions/0015_templates_automations.py` (`template_adds`, `template_reviews`, `automation_runs`)
- Modify: `backend/app/main.py`, `backend/app/records/handlers.py`(임시 `getTemplate` 지움)
- Test: `backend/tests/test_template_gallery.py`

**Interfaces / 응답:** 원본 그대로 — `listTemplates → {templates: [{id, name, description, icon, cover, category, tags, creator, featured?, pageId, outline, adds, rating, reviews, updatedTime, added}]}`, `getTemplatePreview {templateId} → {pageId, recordMap}`, `getTemplate {templateId, spaceId, parent?|applyTo?} → {pageId, recordMap}`, `getAddedTemplates → {added: [{templateId, time, times, pageId, spaceId, myRating}], recordMap}`, `getTemplateReviews {templateId} → {reviews, histogram, mine, canReview}`, `reviewTemplate → {}`, `applyTemplateToDatabase {templateId, blockId} → {blockId, collectionId, recordMap}`.

- [ ] Step 1: 실패하는 테스트 — 목록 10개·미리 보기 레코드(같은 ID 두 번), 개인 섹션에 추가(새 ID, `user_permission editor`, `space_view.private_pages` 맨 앞), 페이지 아래 추가(편집 권한 필요), 빈 페이지에 적용(빈 페이지만, 제목 유지), 빈 데이터베이스에 적용(행 있으면 400, 블록 형식·이름 유지), 평가(추가한 사람만, 한 번, 별 1~5, 길이), 추가 기록, 비로그인 401, 멤버 아님 403
- [ ] Step 2: 실패 확인 → Step 3: 구현 → Step 4: 통과·전체 → Step 5: 커밋 `feat: 템플릿 갤러리(목록·미리 보기·추가·적용·평가)`

### Task 2: 위키와 페이지 검증(`turnIntoWiki`, `undoWiki`, `setPageVerification`, `setPageOwners`, `getVerifiedPages`)

**Files:**
- Create: `backend/app/wiki/__init__.py`, `wiki.py`, `verify.py`
- Modify: `backend/app/records/guard.py`(검증 규칙, `CLIENT_WRITE`), `backend/app/records/handlers.py`(`applyChanges`가 `CLIENT_WRITE` 켬), `backend/app/records/apply.py`(위키 입양 한 줄), `backend/app/main.py`
- Test: `backend/tests/test_wiki.py`

- [ ] 위키 만들기(전체 권한, 일반 페이지만, 하위 페이지는 행·Owner), 되돌리기, Home에 만든 새 페이지는 행, 검증(위키는 모든 요금제, 그 밖은 business, 소유자만, 기한 미래 10년 안), 만료 작업 → 소유자 알림 `verification_expired`, 소유자 지정, 검증된 페이지 목록(멤버만·읽을 수 있는 것만), 클라이언트 위조 거절
- [ ] 커밋 `feat: 위키와 페이지 검증`

### Task 3: 데이터베이스 자동화와 반복 템플릿, 버튼 서버 단계

**Files:**
- Create: `backend/app/automations/__init__.py`, `model.py`, `values.py`, `planner.py`, `recurrence.py`, `engine.py`, `handlers.py`
- Modify: `backend/app/records/apply.py`(감지 한 줄), `backend/app/records/handlers.py`(임시 `getAutomations` 지움), `backend/app/main.py`
- Test: `backend/tests/test_automations.py`, `backend/tests/test_automation_recurrence.py`

- [ ] `getAutomations`·`saveAutomation`·`setAutomationStatus`·`deleteAutomation`·`duplicateAutomation`·`getAutomationRuns`(원본 응답), 편집 권한(멤버 + 전체 권한), 지원하지 않는 단계·수식 거절, 이벤트 감지(순변경, 템플릿 제외, 자동화 쓰기 무시), 실행(만든 사람 권한, 권한 잃으면 멈춤 + 알림), 반복 트리거·반복 템플릿(`setTemplateRecurrence`, 중첩 규칙), `runButtonServerSteps`(알림만, 버튼 설정은 저장된 것에서, 클릭한 사람 편집 권한)
- [ ] 커밋 `feat: 데이터베이스 자동화와 반복 템플릿, 버튼 알림 단계`

### Task 4: 양식 응답과 라이브러리 정보

**Files:**
- Create: `backend/app/forms/__init__.py`, `config.py`, `handlers.py`, `backend/app/library.py`
- Modify: `backend/app/main.py`
- Test: `backend/tests/test_forms.py`, `backend/tests/test_library.py`

- [ ] `getPublicForm`(상태 ok·closed·login·denied·notfound, 미리 보기, 멤버 목록, 관계 행), `submitFormResponse`(검증 오류는 데이터로, 선택지는 있는 것만, 사람은 멤버만, 쓰는 사람: 응답자가 편집할 수 있으면 응답자, 아니면 양식 주인·만든 사람 …, 제출 권한 부여, 템플릿), `emailFormResponse` 안내 오류, `getLibraryPageMeta`(읽을 수 있는 것만, 300개), `getLibraryMeetingNotes` 빈 목록
- [ ] 커밋 `feat: 양식 응답과 라이브러리 페이지 정보`

## 사용자 확인

- 템플릿 갤러리 10개를 한국어로 옮긴 내용(회의록·프로젝트·할 일·주간 계획·읽기 목록·일기·여행·팀 위키·로드맵·습관). 회사에 맞는 템플릿으로 바꿀지
- 위키 밖 페이지 검증은 `business` 요금제 기능이라 지금은 막혀 있음. 모든 워크스페이스에서 쓰게 할지(요금제 표시를 바꾸면 화면도 열림)
- 자동화의 수식 값·변수 정의·웹훅 단계를 쓸 수 없음(수식 엔진을 서버에 옮기지 않음)
- "웹의 누구나" 양식은 로그인한 워크스페이스 사람만 응답

## 다른 계획으로 넘긴 것

- 응답 사본 메일(`emailFormResponse`), 자동화·버튼의 메일·Slack 단계 → 하이웍스 메일 연동
- 데이터베이스를 복제할 때 자동화를 따라 가져가기(원본 `copyAutomationsOfDuplicates`)
- 자동화·버튼의 수식 값(Python 수식 엔진)
- 감사 기록(`audit`)·요청 횟수 제한(`hit`)
