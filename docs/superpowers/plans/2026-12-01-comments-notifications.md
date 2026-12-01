# 댓글·알림 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

> **진행자 메모(2026-12-01):** 사내 로그인 2차 변경이 `users.email` nullable 마이그레이션을 먼저 더한다. 이 계획의 Alembic 번호는 구현할 때 **그때 마지막 번호 다음부터** 차례로 쓴다(계획에 적힌 번호보다 하나 이상 밀릴 수 있음). 사용자 표시는 이메일이 없을 수 있고(사내 아이디 계정), 사람은 계정 ID로 구분한다.


**Goal:** 노션의 댓글·알림이 서버와 함께 원본처럼 동작하게 한다. 댓글·답글·반응·해결·답글 알림 끄기·속성 값 댓글은 지금도 `applyChanges`로 저장되므로, 이번에는 (1) 댓글 권한자의 제안 편집 쓰기 규칙을 더하고, (2) 받은 편지함(알림함)과 안 읽은 수, 일괄 읽음·보관을 실제로 만들고, (3) 댓글·답글·반응·본문 @멘션·데이터베이스 사람 속성 지정·"알림 받기(Notify me)" 구독·리마인더가 알림을 만들게 하고, (4) 멤버 추가 요청과 닫힌 팀스페이스 참여 요청을 받은 편지함에서 승인·거절하게 한다. 알림은 실시간으로 받는 사람 화면에만 간다.

**Architecture:** 원본과 같이 **댓글 레코드(`discussion`·`comment`)는 화면이 `applyChanges`로 쓰고, 서버는 알림을 만든다.** 알림은 `notification` 레코드(받는 사람 `user_id`만 역할 `editor`, 나머지 `none`)다. 알림을 만드는 길은 셋이다. (a) 화면이 저장 뒤 부르는 RPC(`notifyComment`, `notifyReaction`, `notifyMentions`)와 요청·승인 RPC는 `ServerWrite`로 저장한다. (b) 데이터베이스 행 변경에서 생기는 알림(사람 속성 지정, "모든 업데이트" 구독)과 리마인더 예약은 `applyChanges`의 **저장 직전 단계**(`apply.py`)에서 같은 쓰기 트랜잭션 안에 만든다. (c) 예약 시각이 된 리마인더는 서버 안의 예약 작업 실행기가 `ServerWrite`로 저장한다. 세 길 모두 저장된 `notification` 레코드가 기존 커밋 뒤 방송(`hub.broadcast`)을 타고, 허브의 "본인 소유 레코드는 구독 없이도 주인에게" 규칙과 `record_role("notification")`이 받는 사람 한 명에게만 보낸다. 새 코드는 새 패키지 `backend/app/notifications/`에 두고, 제안 편집 규칙만 `app/records/`에 둔다.

**Tech Stack:** Python 3.15, FastAPI, SQLAlchemy 2.0 async + psycopg 3, PostgreSQL 17(JSONB), Alembic, pytest. 화면은 기존 React 19 + Vite(가져온 litpage 코드, 이번 계획에서 고치지 않는다).

**Spec:** `docs/superpowers/specs/2026-11-25-daily-report-dashboard-design.md` (0장·0.1장·0.2장이 우선. 0.1 "AI를 빼고 litpage의 노션 기능은 모두 넣는다", 0.2의 계획 순서 세 번째 "댓글·알림", 0.2 "댓글 작성자·알림 받는 사람은 계정 ID로 구분", 0.2 "메일 발송 수단이 없음")

**범위:** 원본 순서의 세 번째 묶음 "댓글·알림". 원본 `api/modules/comments.ts`(`notifyComment`, `notifyReaction`), `mentions.ts`(`notifyMentions`), `notifications.ts`(`getPageNotifySettings`, `setPageNotifySettings`, `findFollow`, `followersOf`, `notifyLevel`), `inbox.ts`(`getInbox`, `countUnreadInbox`, `markAllNotificationsReadInSpace`, `archiveReadNotifications`, `archiveAllNotifications`), `requests.ts`의 팀 참여 부분(`requestJoinTeam`, `decideAccessRequest`의 `team_join`, `getMyAccessRequests`, `access_requests` 테이블), `workspace.ts`·`membership.ts`·`notify.ts`의 멤버 추가 요청 알림(`notifyWorkspaceRequest`, `memberRequestResolved`, `notifyWorkspaceRequestResolved`), 서버 모듈 `notify.ts`(`pushNotification`, `updateNotification` — 메일 부분 제외), `activityNotify.ts`, `scheduler.ts`, `reminders.ts`, `authz.ts`의 `suggestionEditProblem`, 공유 로직 `packages/shared/src/richtextSuggest.ts` 일부와 `richtext.ts`의 `toReadableText`를 다룬다. 페이지 접근 요청·게스트 초대 요청·페이지 초대 알림은 공유 계획, 페이지 업데이트 패널(`getPageUpdates`)은 기록·휴지통 계획이다(맨 끝 "다른 계획으로 넘긴 것").

**참고 원본(포팅 기준):** litpage f55fead, 저장소 밖 `C:\Users\sentinel\Desktop\기획\litpage-ref`(읽기만, 실행·설치 금지). 화면이 부르는 RPC 이름·인자·응답 모양은 `frontend/apps/web/src`의 `features/comments/comments.tsx`(`notifyComment`, `notifyReaction`, 토론 팝오버의 알림 종), `comments/suggestEdits.ts`(제안의 `notifyComment`), `comments/unread.ts`(알림 레코드의 `read`를 `applyChanges`로 바꿈), `editor/inline/MentionMenus.tsx`(`notifyMentions`), `page/PageMenu.tsx`(Notify me), `shell/InboxPanel.tsx`, `shell/inbox/rows.tsx`·`grouping.ts`·`notifyLevels.ts`·`desktopPush.ts`, `shell/access/access.ts`·`RequestTeamDialog.tsx`(`requestJoinTeam`, `getMyAccessRequests`, `decideAccessRequest`), `database/properties/PropertyMenus.tsx`(사람 속성 `notification_mode`, 날짜 속성 `default_reminder`), `editor/inline/DatePicker.tsx`·`MentionMenus.tsx`(리마인더), `settings/sections/notifications.tsx`에서 확인했다. 화면은 개별 알림의 읽음·보관을 `applyChanges`의 `notification` `update`로 하므로 원본의 `setNotificationsRead`·`archiveInboxItems`·`markNotificationsRead`는 부르지 않는다.

## 이번 계획의 결정 [제안]

- **메일은 보내지 않는다.** 원본의 알림 메일(`notification-email` 작업, 5분 지연·"항상 메일로"), 페이지 업데이트·워크스페이스 요약 메일(`digests.ts`), 초대 메일은 모두 옮기지 않는다(스펙 0.2 "메일 발송 수단이 없음"). 설정 › 알림의 "이메일 알림" 스위치는 지금처럼 `user_settings`·`space_view`에 저장되지만 아무 효과가 없다. 효과가 없는 스위치를 보여 주지 않도록 그 묶음과 Slack 항목은 화면에서 숨긴다(Task 3 Step 6, 진행자 결정 2026-12-01: AI 기능처럼 코드는 지우지 않고 화면에서만 숨김). 데스크톱 알림(`desktopPush.ts`)은 화면이 받은 알림 레코드로 브라우저 알림을 띄우는 화면 기능이라 서버 일이 없다.
- **알림은 레코드 방송으로 전달한다(`hub.notify_user`는 쓰지 않는다).** 원본 `pushRecord`는 `notifyUser`로 `{"type": "records", "records": [{table: "notification", ..., role: "editor"}]}`를 따로 보낸다. 이 저장소에서는 알림을 `ServerWrite`나 `applyChanges` 트랜잭션으로 저장하면 커밋 뒤 방송이 같은 모양(`origin: null`만 더해짐)으로 주인에게만 보낸다. 동시에 진행 중인 `2026-12-01-database-followups.md` Task 2가 방송을 대기열로 바꾸면 `notify_user`는 대기열을 건너뛰어 알림이 그 알림이 가리키는 댓글 레코드보다 먼저 도착할 수 있다. 방송 한 길로 보내면 커밋 순서가 유지된다. `notify_user`는 지우지 않고 그대로 둔다.
- **데이터베이스 활동 알림과 리마인더 예약은 쓰기 트랜잭션 안(저장 직전 단계)에서 만든다(원본은 커밋 뒤 `onCommit`).** 같은 잠금·같은 트랜잭션이라 거절된 호출은 알림도 예약도 남기지 않고, 커밋 뒤 훅에 사용자 ID·이전 값을 넘기려고 훅 모양을 바꿀 필요도, 따로 DB 세션을 열 필요도 없다. `apply.py` 저장 직전 단계 순서: 권한 검사 → 팀 사이드바 → 복제 표시 데이터 소스 복사 → 행 기본값 → **활동 알림(Task 7)** → **리마인더 동기화(Task 11)** → 모양 검사 → 저장. 행 기본값 뒤라서 "만든 사람" 기본값으로 들어간 본인은 알림을 받지 않는다(본인 제외 규칙).
- **알림 폭주 방지는 원본 그대로 옮긴다.** 본문 멘션은 (받는 사람, 블록, 보낸 사람)마다 60초에 한 번(DB에서 최근 알림 확인), 사람 속성 지정은 (받는 사람, 행, 속성)마다 60초, "모든 업데이트"는 (받는 사람, 행, 보낸 사람)마다 5분(둘 다 프로세스 메모리, 원본과 같음). 받는 사람 상한(멘션 20명, 그룹 5개·그룹당 500명, 승인자 20명)도 같다. 원본의 요청 횟수 제한(`hit()` — 워크스페이스 밖 사람의 댓글 알림 시간당 30회, 팀 참여 요청 시간당 30회)은 이전 계획들처럼 옮기지 않는다.
- **서버가 만드는 알림 본문 문구는 한국어로 한다.** 원본은 알림에 미리 만든 문구를 저장한다(`activity.text` 등). 멘션 이름 대신 `@알 수 없는 사용자`, 지운 그룹 `@삭제된 그룹`, 제목 없는 페이지 `제목 없음`, 제안 요약 `추가: “…”`·`삭제: “…”`·`바꾸기: “…” → “…”`·`서식: “…”`·`편집 제안`, 리마인더 날짜 `2026년 12월 10일 오후 2:30`. 받은 편지함의 머리글("tagged you in" 등)은 화면 문구라 이번에 바꾸지 않는다.
- **리마인더의 시간대 기본값은 `Asia/Seoul`이다(원본은 `UTC`).** 날짜 값에 `time_zone`이 있으면 그것, 없으면 리마인더를 건 사람의 `effective_time_zone`, 그것도 없으면 `Asia/Seoul`. 데이터베이스 계획의 템플릿 변수 결정과 같다. `app.members.people.effective_time_zone`에 `default` 인자를 더하고 기존 호출(프로필 현지 시각)은 `UTC` 그대로 둔다.
- **예약 작업 실행기는 서버 프로세스 안의 폴링 태스크 하나다.** `scheduled_jobs` 테이블에 저장하므로 재시작해도 남고, 첫 폴링에서 밀린 작업을 실행한다. 15초마다 확인한다(원본은 다음 작업 시각에 맞춘 타이머 — 사내 규모에서 15초 오차는 문제가 없다고 판단). FastAPI 수명 주기(lifespan)에서 켜고 끈다. 테스트는 `httpx.ASGITransport`가 수명 주기를 돌리지 않으므로 타이머가 켜지지 않고, `run_due_jobs`를 직접 부른다. 프로세스 하나(uvicorn 워커 1개) 전제다.
- **페이지 접근 요청은 공유 계획으로 넘기고, 이번에는 팀 참여 요청만 만든다.** `access_requests` 테이블과 `decideAccessRequest`는 이번에 만들되 `team_join` 종류만 처리한다. 지금은 다른 종류의 요청을 만드는 길이 없다. 공유 계획이 `page_access`·`page_edit`·`guest_invite`를 더한다.
- **화면이 부르지 않는 원본 RPC는 만들지 않는다:** `getPageDiscussions`(화면은 `loadPage`로 토론을 받는다), `markNotificationsRead`, `setNotificationsRead`, `archiveInboxItems`, `getNotifications`, `notifyMention`, `getAccessRequest`, `getPageReminders`, 개발용 `createTestNotification`·`devRunScheduler`.
- **복제·템플릿·CSV처럼 서버가 사용자 대신 쓰는 호출에도 활동 알림이 생긴다(원본과 같음).** 예: 담당자가 들어 있는 행을 복제하면 복사본은 새 행이므로 그 담당자가 "속성에 추가됨" 알림을 받는다. 원본 `onCommit`이 모든 `applyTransactions`에 돌기 때문이다.
- **알림 조회용 색인을 더한다(Alembic `0005`).** `records`에 `tbl = 'notification'`인 행의 `(data->>'user_id', space_id)`, `tbl = 'follow'`인 행의 `data->>'navigable_block_id'` 부분 색인. 테스트 DB는 `Base.metadata.create_all`로 만들므로 색인은 마이그레이션에만 두고 마이그레이션 테스트로 확인한다(테스트 결과에는 영향 없음).
- **화면 문구는 이번에 바꾸지 않는다.** 받은 편지함·댓글 화면 문구 상당수가 영어지만 가져온 화면 전체의 문제라 따로 다룬다. 서버가 새로 내는 오류 문구는 한국어다.

## Global Constraints

- 화면에 새로 보이는 문구와 서버 오류 메시지는 모두 한국어. 제품 이름은 `CoolNotion!`. guard 내부 거절 사유(서버 기록에만 남고 화면에는 정해진 문구가 감)는 원본 영어 그대로 둔다.
- Python 3.15 시스템 인터프리터, uv `python-preference = "only-system"`. **새 Python 패키지는 넣지 않는다.** 시간대는 표준 `zoneinfo`(Windows에서는 이미 설치된 `tzdata`), 해시는 `hashlib`.
- 이 PC는 애플리케이션 제어 정책 때문에 `uv run alembic`, `uv run pytest` 같은 실행 파일 호출이 막힌다. 항상 `python -m` 형식을 쓴다.
  - 백엔드 테스트: `uv run --directory backend python -m pytest -q -p no:cacheprovider` (파일 하나만이면 뒤에 `tests/test_x.py`)
  - 마이그레이션: `uv run --directory backend python -m alembic upgrade head`
  - 화면 테스트: `pnpm --dir frontend/apps/web test`, 타입 검사: `pnpm --dir frontend/apps/web typecheck` (이번 계획은 화면 코드를 고치지 않으므로 Task 12 전에 한 번만 확인)
- 사람은 계정 ID(`users.id` = `lit_user` ID)로 구분한다. 알림의 `user_id`·`actor_id`, 댓글의 `created_by_id`, 요청의 `requester_id`·`resolved_by`는 모두 계정 ID다. 로그인 방식(`app/auth/*`)은 고치지 않는다. 어떤 경로도 계정을 새로 만들지 않는다.
- 원본 프로토콜과 같은 모양: RPC는 `POST /api/rpc/{name}`, 각 RPC의 응답 최상위 키는 Task마다 적은 원본 값 그대로. 레코드 맵은 `RecordMapBuilder`로 만들고, 알림·구독 레코드는 역할 `editor`로 넣는다(원본 `rm.add('notification', n, 'editor')`).
- 레코드 쓰기 통로: 사용자를 대신하는 쓰기(본인 알림 일괄 읽음·보관, 구독 설정)는 `app.databases.common.apply_as_user`(안에서 `apply_transactions`, guard 전체 검사)로, 알림 만들기·고치기와 요청 승인처럼 다른 사람 레코드를 바꾸는 서버 쓰기는 `ServerWrite`로, `applyChanges` 안에서 생기는 알림·예약은 `apply.py` 저장 직전 단계에서만. RPC 처리 함수에서 `put_record`·`seed.save`를 직접 부르지 않는다. 이번 계획의 서버 쓰기는 모두 **출처 없이**(`origin_client_id=None`, `ServerWrite(ctx.db)`) 방송한다(초대·멤버 계획 Task 12에서 배운 점).
- 권한은 서버가 확인한다. 알림은 받는 사람이 그 블록을 볼 수 있을 때만(`effective_role != "none"`), 데이터베이스 속성 값 댓글은 그 값을 볼 수 있을 때만(`property_thread_visible`) 만든다. 오류는 기존 클래스로: 401 `UnauthorizedError("로그인이 필요합니다.")`, 400 `ValidationError`, 403 `PermissionDenied`, 404 `NotFoundError`.
- 기존 규칙을 깨지 않는다: 같은 워크스페이스 멤버가 아닌 사람에게는 `lit_user.email`을 빼고 보낸다. 일반 멤버에게는 space의 `invite_link_code`·`settings.member_requests`를 빼고 보낸다. 속성 권한 가리기는 그대로다.
- 서버는 프로세스 하나(uvicorn 워커 1개). 원본의 요청 횟수 제한(`hit()`)·감사 기록(`audit()`)·검색 색인·스냅샷·메일은 옮기지 않는다.
- 비밀번호·토큰 값은 계획·코드·로그 어디에도 적지 않는다. 샘플 계정 비밀번호는 `backend/.env`의 `SAMPLE_USER_PASSWORD`를 읽는다.
- 임시 파일(pytest 캐시, 로그, 빌드 결과, 스크린샷)은 커밋하지 않는다. `git add`는 경로를 하나씩. 테스트는 `-p no:cacheprovider`로 돌린다. 테스트 DB는 하나라서 테스트를 동시에 두 곳에서 돌리지 않는다(11-30 로그).
- 테스트 도우미: `backend/tests/members_fixtures.py`(`call(client, name, body, headers=None)`, `as_user`, `add_now`, 픽스처 `mws`·`hooks`), `backend/tests/db_fixtures.py`(`create_database`, `set_fields`, `add_permissions`, `person`, `text`, `private_page`, 픽스처 `dbws`), `backend/tests/test_apply_changes.py`의 `op`·`tx`·`apply`. `applyChanges`는 같은 트랜잭션 ID를 다시 보내면 건너뛰고 200을 주므로 **호출마다 새 ID**(`tx()`의 기본값)를 쓴다. 이번 계획은 `backend/tests/comment_fixtures.py`(Task 4)를 더한다.
- 동시에 진행 중인 계획 `2026-12-01-database-followups.md`가 `app/realtime/hub.py`·`access.py`와 `app/databases/*`를 고친다. 이 계획은 허브 내부를 고치지 않는다. 실시간 전달을 확인하는 테스트는 방송 뒤 `await hub.drain()`을 기다린 다음 본다(대기열로 바뀐 뒤에도 그대로 맞는 지점). 두 계획이 `app/records/apply.py`를 함께 고치게 되면 저장 직전 단계 순서(위 결정)를 지켜 합친다. 가능하면 그 계획을 먼저 끝낸다.
- 커밋 단계마다 `AGENTS.md`대로 개발 로그 `docs/agent_dev_log/YYYY-MM-DD.md`(작업한 날짜)를 먼저 갱신하고, **사용자 승인을 받은 뒤** 커밋한다(사용자가 이 계획의 작업별 커밋을 일괄 승인하면 각 Step 5의 "승인 후"는 그것으로 충족된다). 구현 담당(서브에이전트)은 커밋하지 않고 변경만 남기며, 커밋은 진행자가 한다. 푸시는 따로 확인한다. 백엔드 개발 서버는 코드 변경 뒤 `--reload`가 믿을 만하지 않아 진행자가 다시 켠다.

## Review Focus

- **볼 수 없는 사람에게 가는 알림**: 페이지를 볼 수 없는 사람, 속성 권한으로 숨긴 값의 댓글, 행 단위 규칙으로 그 행에 들어오지 못하는 사람에게 알림이 만들어지거나 받은 편지함에 보이면 안 된다. 나중에 권한을 잃은 페이지의 알림도 받은 편지함에서 빠져야 한다 → Task 2 `test_inbox_hides_unreadable`, Task 5 `test_comment_notify_skips_no_access`, `test_property_thread_notify_hidden`, Task 6 `test_mentions_rules`, Task 7 `test_assignment_needs_access`, Task 11 `test_reminder_recipients`.
- **남을 사칭하거나 남의 알림을 건드리기**: 자기가 쓰지 않은 댓글로 `notifyComment`를 부르거나, 블록 본문에 없는 사람에게 `notifyMentions`로 알림을 보내거나, 반응하지 않은 이모지로 `notifyReaction`을 부르거나, 다른 사람의 알림을 일괄 읽음·보관하면 안 된다 → Task 5 `test_notify_comment_author_only`, `test_notify_reaction_rules`, Task 6 `test_mentions_rules`, Task 2 `test_bulk_actions_own_only`.
- **댓글 권한자의 제안 편집**: 댓글 권한자는 블록 본문을 자기 제안(`si`·`sr`·`sa`·`sua` 주석)으로만 바꿀 수 있고, 받아들인 본문을 직접 고치거나 자기 제안을 수락하거나 남의 제안을 지우거나 다른 속성을 바꾸면 안 된다 → Task 4 `test_commenter_suggests_only`, `test_suggestion_only_edit`.
- **알림 폭주**: 같은 멘션을 되돌리기·다시 하기로 반복하거나, 담당자를 뺐다 넣거나, 행을 연달아 고쳐도 정해진 간격 안에서는 알림이 하나여야 한다. 받는 사람 상한을 넘지 않아야 한다 → Task 6 `test_mention_once_a_minute`, Task 7 `test_assignment_throttled`, `test_follow_updates_throttled`.
- **거절된 호출의 흔적**: 권한 검사에 걸린 `applyChanges`는 활동 알림도 리마인더 예약도 남기지 않아야 한다 → Task 7 `test_rejected_call_creates_no_notification`, Task 11 `test_rejected_call_schedules_nothing`.
- **리마인더 중복·누락**: 재시작해도 남고, 지난 시각의 리마인더는 예약하지 않고, 지운 블록·지운 리마인더는 취소되고, 한 번 보낸 리마인더는 다시 저장해도 또 보내지 않아야 한다 → Task 10 `test_jobs_survive_and_retry`, Task 11 `test_sync_schedules_and_cancels`, `test_fired_once`.

---

### Task 1: 알림 기반 — 알림 만들기·고치기·조회와 읽을 수 있는 본문

**Files:**
- Create: `backend/app/notifications/__init__.py`, `backend/app/notifications/notify.py`
- Create: `backend/alembic/versions/0005_notification_indexes.py`
- Modify: `backend/app/records/richtext.py` (`to_readable_text`), `backend/app/records/pages.py` (`page_id_of`)
- Test: `backend/tests/test_notify.py`, `backend/tests/test_richtext.py`(케이스 추가), `backend/tests/test_realtime_hub.py`(케이스 추가)

**Interfaces:**
- Consumes: `ServerWrite`(`save`, `get`), `store.new_id`·`now_ms`·`records`, `recordmap.member_space_ids`, `permissions.Lookup`
- Produces:
  - `richtext.py`: `def to_readable_text(rt, resolve: Callable[[list], str] | None = None) -> str` — 원본 `toReadableText`: 원자 주석(`‣`·`⁍` 자리의 `u`·`p`·`d`·`g`·`e`·`lm` 등)이 있는 조각은 `resolve(주석)`(없으면 `e`만 값, 나머지 빈 문자열), 그 밖은 글자 그대로
  - `pages.py`: `async def page_id_of(lookup: Lookup, block: dict) -> str` — 원본 `search.ts` `pageIdOf`: 블록에서 위로 올라가며 `page`·`collection_view_page`이거나 `parent_table == "collection"`(행)이면 그 ID, `parent_table`이 `block`이 아니면 그 ID, 부모가 없으면 시작 블록 ID. 순환은 한 번 본 ID에서 멈춘다
  - `notify.py`(원본 `notify.ts`·`inbox.ts`의 조회 부분):
    - `def make_notification(*, user_id: str, space_id: str, type: str, navigable_block_id: str | None = None, actor_id: str | None = None, discussion_id: str | None = None, comment_id: str | None = None, activity: dict | None = None, now: int | None = None) -> dict` — `{"id": new_id(), "user_id", "space_id", "type", "read": False, "archived": False, "created_time": now or now_ms(), ...}`. 값이 `None`인 필드와 `activity` 안의 `None` 값은 넣지 않는다(원본 JSON의 `undefined`)
    - `async def push_notification(w: ServerWrite, **fields) -> dict` — `make_notification` 후 `w.save("notification", rec)`
    - `async def update_notification(w: ServerWrite, id: str, patch: dict) -> dict | None` — 원본 `updateNotification`: 최신 값에 `patch`를 덮되 `activity`는 얕게 합친다. 없으면 `None`
    - `async def notifications_of(db, user_id: str, space_id: str, limit: int = 1000) -> list[dict]` — `tbl = 'notification'`, `space_id`, `data->>'user_id'`, `created_time` 내림차순
    - `async def guest_notifications(lookup: Lookup, user_id: str, limit: int = 300) -> list[dict]` — 본인 알림 중 `member_space_ids`에 없는 공간의 것(게스트로 받은 초대·승인)
    - `async def my_notifications(lookup, user_id, space_id) -> list[dict]` — 두 목록을 합쳐 `created_time` 내림차순 1000개
    - `async def unread_count(lookup, user_id, space_id) -> int` — 그 공간에서 `read`·`archived`가 참이 아닌 것 + 게스트 알림 중 같은 조건
    - `async def notifications_by_activity(db, key: str, value: str) -> list[dict]` — `data->'activity'->>key = value`(요청 ID로 승인자들의 알림 찾기)
    - `def mentioned_user_ids(rt) -> list[str]`, `def mentioned_group_ids(rt) -> list[str]` — `["u", id]`·`["g", id, ...]` 주석, 처음 나온 순서, 중복 없음
    - `async def readable(lookup: Lookup, rt, max_len: int = 400, *, space_id: str | None = None) -> str` — `to_readable_text`에 넘길 이름을 먼저 읽어 둔다: `u` → `@이름`(없으면 `@알 수 없는 사용자`), `g` → `@그룹 이름`(주석의 공간 또는 `space_id`의 `settings.groups`, 없으면 `@삭제된 그룹`), `p` → 페이지 제목(없으면 `제목 없음`), `d` → `start_date`, `e` → 값, `lm` → `title` 또는 `href`. 결과를 `max_len`자로 자른다
  - Alembic `0005`(down_revision `0004`): `ix_records_notification_user`(`((data->>'user_id')), space_id`, `WHERE tbl = 'notification'`), `ix_records_follow_page`(`((data->>'navigable_block_id'))`, `WHERE tbl = 'follow'`). downgrade는 두 색인을 지운다

- [ ] **Step 1: 실패하는 테스트 작성**
  - `test_richtext.py`에 `test_to_readable_text`: `[["안녕 "], ["‣", [["u", "u1"]]], [" 님 "], ["‣", [["e", "😀"]]]]`를 `resolve` 없이 → `"안녕  님 😀"`, `resolve=lambda a: "@홍" if a[0] == "u" else ""` → `"안녕 @홍 님 "`, `None` → `""`
  - `test_notify.py`(`mws` 사용, 알림은 `async with ServerWrite(db) as w: await push_notification(w, ...)`로 만든다):
    - `test_make_notification_shape`: `make_notification(user_id="u", space_id="s", type="mention", activity={"text": "x", "message": None}, now=5)`의 키가 정확히 `{"id", "user_id", "space_id", "type", "read", "archived", "created_time", "activity"}`, `activity == {"text": "x"}`, `read is False`
    - `test_push_and_update(hooks)`: u2에게 `mention` 알림 → 저장됨, `version == 1`, 잡힌 방송 하나에 그 알림, origin `None`. `update_notification(w, id, {"activity": {"status": "approved"}})` → `activity`에 원래 키와 `status`가 함께 있음, `version == 2`
    - `test_my_notifications_and_unread`: u2의 공간 S 알림 셋(하나는 `read: True`, 하나는 `archived: True`)과 u2가 멤버가 아닌 공간 S2의 알림 하나 → `my_notifications(lookup, u2, S)`가 네 개를 최신순으로, `unread_count == 2`(S의 안 읽은 것 하나 + S2 것 하나). u1의 목록에는 없음
    - `test_notifications_by_activity`: `activity.request_id == "r1"`인 알림 둘과 다른 하나 → `"r1"`로 둘
    - `test_readable`: 텍스트에 u2 멘션, 없는 사용자 멘션, 그룹 멘션(그룹 `g1` 이름 `영업`), 지운 그룹, 페이지 멘션(제목 없는 페이지) → `"@김철수 @알 수 없는 사용자 @영업 @삭제된 그룹 제목 없음"`처럼 이어진 값. `max_len=3`이면 앞 세 글자
    - `test_page_id_of`: 팀 홈 아래 텍스트 블록 → 팀 홈 ID, 텍스트 아래 중첩 텍스트 → 팀 홈 ID, 데이터베이스 행 안의 텍스트 → 행 ID, 팀 홈 자신 → 자신
    - `test_migration_creates_notification_indexes(test_database_url_env)`: `test_migrations.py`처럼 `python -m alembic upgrade head` 뒤 `pg_indexes`에 두 색인 이름이 있고 `downgrade base` 성공
  - `test_realtime_hub.py`에 `test_notification_goes_to_owner_only`: 가짜 Access(`role`은 `notification`이면 `user_id`가 같을 때 `editor` 아니면 `none`), u1·u2 두 클라이언트가 공간 S를 구독하지 않은 상태에서 u2 알림 변경을 `broadcast` → `drain()` 뒤 u2만 `records` 메시지를 받고 `records[0]["role"] == "editor"`
- [ ] **Step 2: 실패 확인** — `uv run --directory backend python -m pytest -q -p no:cacheprovider tests/test_notify.py tests/test_richtext.py tests/test_realtime_hub.py` → FAIL
- [ ] **Step 3: 구현** — 위 Interfaces대로. 원본 함수 이름을 각 함수 docstring에 적는다. 허브는 고치지 않는다(이미 주인 규칙이 있다 — 테스트가 그것을 고정한다)
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 전체 백엔드 테스트 PASS. 개발 DB도 `uv run --directory backend python -m alembic upgrade head`(0004 → 0005)
- [ ] **Step 5: 커밋** — 개발 로그 갱신, 승인 후 `git add backend/app/notifications/__init__.py backend/app/notifications/notify.py backend/alembic/versions/0005_notification_indexes.py backend/app/records/richtext.py backend/app/records/pages.py backend/tests/test_notify.py backend/tests/test_richtext.py backend/tests/test_realtime_hub.py docs/agent_dev_log/YYYY-MM-DD.md` → `feat: 알림 레코드 만들기·조회 기반`

### Task 2: 받은 편지함 RPC

**Files:**
- Create: `backend/app/notifications/inbox.py`
- Modify: `backend/app/main.py` (`import app.notifications.inbox  # noqa: F401`), `backend/app/records/handlers.py` (임시 `countUnreadInbox`·`getInbox` 지움)
- Modify: `backend/tests/test_pages.py` (`STUB_KEYS`에서 `countUnreadInbox`·`getInbox` 지움)
- Test: `backend/tests/test_inbox.py`

**Interfaces:**
- Consumes: Task 1 `my_notifications`·`unread_count`·`page_id_of`, `pages.add_ancestors`, `propaccess.property_thread_visible`, `effective_role`, `apply_as_user`, `RecordMapBuilder`
- Produces (원본 `inbox.ts` 응답 모양):
  - `def inbox_type_of(type: str) -> str` — 원본 표 그대로: `invite`·`access_request`·`access_requested`·`access_granted`·`team_join_requested` → `access`, `comment`·`reply`·`reaction` → `discussions`, `mention`·`property_mention`·`reminder` → `mentions`, `button`·`automation`·`agent` → `automations`, `space_invite`·`team_invite`·`team_join_approved`·`space_member_requested`·`workspace` → `workspace`, 나머지(`page_edit` 등) → `updates`
  - `async def page_of_notification(lookup, n: dict) -> dict | None` — `activity.page_id`가 있으면 그 블록, 아니면 `navigable_block_id` 블록의 `page_id_of` 블록(없으면 그 블록)
  - RPC `getInbox {spaceId, status, types}` → `{"notificationIds", "items": [{"id", "pageId", "group", "requesterRole"?}], "updates": [{"pageId", "editorId", "time", "created"}], "unreadCount", "recordMap"}`: `status`가 `unread`·`archived`·`workspace`가 아니면 `all`. `types`가 비지 않은 목록이면 그 그룹만. `workspace`가 아니면 `my_notifications`를 돌며 `unread`(읽음·보관 제외), `archived`(보관만), `all`(보관 제외)로 거르고, 페이지가 있는데 볼 수 없으면 빼되 `access_requested`이고 `activity.kind == "guest_invite"`면 페이지만 숨기고 남긴다. `discussion_id`가 있고 `property_thread_visible`이 거짓이면 뺀다. 레코드 맵: 알림(`editor`), 페이지와 조상(`add_ancestors`)과 페이지의 `collection_id` collection, 페이지와 다른 `navigable_block_id` 블록, `actor_id` 사용자(`reader`), 토론이 있고 그 부모 블록을 볼 수 있으면 토론·부모 블록·마지막 댓글 20개와 그 작성자, `activity.team_id` 팀, `activity.resolved_by_id` 사용자. `access_requested`면 `requesterRole = 페이지에 대한 actor 역할`. `workspace`면 그 공간의 살아 있는 `page`·`collection_view_page` 블록을 `last_edited_time` 내림차순 300개 중 행이 아니고 볼 수 있는 것 100개: 블록·조상·`last_edited_by_id` 사용자, `created = abs(last_edited_time - created_time) < 60_000`
  - RPC `countUnreadInbox {spaceId}` → `{"count"}`
  - RPC `markAllNotificationsReadInSpace {spaceId}` → `{"count"}` — `my_notifications` 중 안 읽고 보관하지 않은 것에 `{"read": True}`
  - RPC `archiveReadNotifications {spaceId}` → `{"count"}` — 읽었고 보관하지 않은 것에 `{"archived": True}`
  - RPC `archiveAllNotifications {spaceId}` → `{"count"}` — 보관하지 않은 것 모두에 `{"archived": True}`
  - 세 일괄 RPC는 공간별로 묶어 `apply_as_user(ctx, uid, space_id, [notification update 연산...])`(guard가 본인 알림인지 다시 본다). 대상이 없으면 쓰지 않고 `{"count": 0}`. 모든 RPC 로그인 필요(401)

- [ ] **Step 1: 실패하는 테스트 작성** — `test_inbox.py`(`dbws`, 알림은 Task 1 `push_notification`으로 준비):
  - `test_inbox_type_of`: `mention`→`mentions`, `comment`→`discussions`, `page_edit`→`updates`, `team_join_requested`→`access`, `space_member_requested`→`workspace`, `알수없음`→`updates`
  - `test_get_inbox_lists_own`: 팀 홈의 텍스트 블록 B에 u2 `mention`(시각 1)과 B의 토론 D(댓글 2개)에 u2 `comment`(시각 2, `discussion_id`·`comment_id`) → u2의 `getInbox {spaceId}` → `notificationIds == [comment, mention]`, `items[0] == {"id": comment, "pageId": 팀 홈, "group": "discussions"}`, `recordMap`에 두 알림(역할 `editor`)·팀 홈·B·D·댓글 둘·u1(actor) 사용자, `unreadCount == 2`. u1의 `getInbox`에는 없음
  - `test_inbox_status_and_types`: 읽은 것·보관한 것을 섞어 `unread`·`archived`·`all` 결과가 원본 규칙대로, `types: ["mentions"]` → 멘션만
  - `test_inbox_hides_unreadable`: u1 개인 페이지의 블록을 가리키는 u2 알림 → 빠짐. 데이터베이스 행의 `property_id: "pay"` 토론 알림(`pay`는 u2에게 `none`) → 빠짐. `access_requested`(`activity.kind: "guest_invite"`) → 남고 `pageId is None`
  - `test_inbox_guest_items`: u4(공간 S의 멤버 아님)의 S 알림 → u4가 자기 공간 S4로 부른 `getInbox`·`countUnreadInbox`에 나옴
  - `test_inbox_workspace_updates`: `status: "workspace"` → `notificationIds == []`, `updates`에 팀 홈(`editorId == u1`, `created` 참), u1 개인 페이지는 u2 결과에 없음, 데이터베이스 행 없음
  - `test_bulk_actions(hooks)`: u2 안 읽음 둘·읽음 하나 → `markAllNotificationsReadInSpace` `{"count": 2}`, 저장된 셋 모두 `read`, 방송 origin `None`. `archiveReadNotifications` `{"count": 3}`, 그 뒤 `archiveAllNotifications` `{"count": 0}`
  - `test_bulk_actions_own_only`: u1·u2 알림이 섞여 있어도 u2의 일괄 RPC는 u2 것만 바꾼다
  - `test_inbox_requires_login`: 다섯 RPC 모두 401
- [ ] **Step 2: 실패 확인** — `uv run --directory backend python -m pytest -q -p no:cacheprovider tests/test_inbox.py tests/test_pages.py` → FAIL
- [ ] **Step 3: 구현**
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 전체 백엔드 테스트 PASS
- [ ] **Step 5: 커밋** — 개발 로그 갱신, 승인 후 `git add backend/app/notifications/inbox.py backend/app/main.py backend/app/records/handlers.py backend/tests/test_pages.py backend/tests/test_inbox.py docs/agent_dev_log/YYYY-MM-DD.md` → `feat: 받은 편지함·안 읽은 수·일괄 읽음과 보관`

### Task 3: 페이지 알림 받기 설정(Notify me)

**Files:**
- Create: `backend/app/notifications/follows.py`
- Modify: `backend/app/main.py`
- Test: `backend/tests/test_follows.py`

**Interfaces:**
- Consumes: `apply_as_user`, `effective_role`, `RecordMapBuilder`
- Produces (원본 `notifications.ts`):
  - `LEVELS = ("all_comments", "replies_and_mentions", "all_updates", "important_updates")`
  - `async def find_follow(db, user_id: str, page_id: str) -> dict | None`
  - `async def followers_of(db, page_id: str) -> list[dict]` — `following`이 `False`가 아닌 것
  - `def notify_level(user_id: str, page: dict, follow: dict | None) -> str` — 구독이 있으면 `following is False`면 `replies_and_mentions`, 아니면 `follow_settings.level`(없으면 `all_comments`). 없으면 만든 사람은 `all_comments`, 나머지 `replies_and_mentions`
  - RPC `getPageNotifySettings {pageId}` → `{"level", "followId", "recordMap"}`: 페이지가 없거나 볼 수 없으면 404 `페이지를 찾을 수 없습니다.`. 구독이 있으면 레코드 맵에 `follow`(`editor`), `followId`는 그 ID 아니면 `None`
  - RPC `setPageNotifySettings {pageId, level}` → `{"level", "followId", "recordMap"}`: 같은 404. `level`이 `LEVELS`에 없으면 `all_comments`, `all_updates`·`important_updates`는 행(`parent_table == "collection"`)이 아니면 `all_comments`. 기존 구독이 있으면 그 ID와 `created_time`을 유지해 `{"id", "user_id", "navigable_block_id", "following": True, "created_time", "space_id", "follow_settings": {"level"}}`을 `set` — `apply_as_user` 한 번. 레코드 맵은 바뀐 `follow`(`editor`)

- [ ] **Step 1: 실패하는 테스트 작성** — `test_follows.py`(`dbws`):
  - `test_default_levels`: u1이 만든 팀 홈 → u1 `getPageNotifySettings` `{"level": "all_comments", "followId": None}`, u2 → `replies_and_mentions`. u1 개인 페이지를 u2가 부르면 404, 비로그인 401
  - `test_set_level`: u2가 팀 홈에 `replies_and_mentions` → 응답 `followId`가 문자열, `recordMap.follow`에 그 레코드, 저장된 `follow_settings.level`. 다시 `all_comments` → 같은 `followId`·같은 `created_time`. `getPageNotifySettings`가 새 값
  - `test_set_level_rules`: `level: "엉뚱함"` → `all_comments`, 일반 페이지에 `all_updates` → `all_comments`, 데이터베이스 행에 `important_updates` → 그대로. 읽기 권한(`reader`)만 있는 행에도 설정 가능
  - `test_followers_of`: 구독 둘과 `following: False` 하나(`set_fields`로 준비) → `followers_of`가 둘
- [ ] **Step 2: 실패 확인** — `uv run --directory backend python -m pytest -q -p no:cacheprovider tests/test_follows.py` → FAIL
- [ ] **Step 3: 구현**
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 전체 백엔드 테스트 PASS
- [ ] **Step 5: 커밋** — 개발 로그 갱신, 승인 후 `git add backend/app/notifications/follows.py backend/app/main.py backend/tests/test_follows.py docs/agent_dev_log/YYYY-MM-DD.md` → `feat: 페이지 알림 받기 설정`
- [ ] **Step 6: 메일·Slack 설정 숨기기(화면)** — `frontend/apps/web/src/features/settings/` 알림 설정에서 "이메일 알림" 묶음(Activity·Always·Page updates·Workspace digest)과 Slack 항목을 렌더링하지 않는다(코드는 지우지 않고 숨김, AI 숨김과 같은 방식이 있으면 그것을 따른다). 화면 테스트가 있으면 숨김을 확인하는 테스트 하나. `pnpm --dir frontend/apps/web test`·`typecheck` 통과. 같은 커밋에 넣는다.

### Task 4: 댓글 쓰기 규칙 확인과 댓글 권한자의 제안 편집

**Files:**
- Create: `backend/app/records/suggest.py`
- Modify: `backend/app/records/guard.py` (`_decide`의 `block` 분기, `TxGuard.__init__`의 `suggested_blocks`, 모듈 docstring의 "옮기지 않은 것"에서 "댓글 권한자의 제안 편집" 지움)
- Create: `backend/tests/comment_fixtures.py` (테스트 도우미, 수집 대상 아님)
- Test: `backend/tests/test_suggest.py`, `backend/tests/test_comment_rules.py`

**Interfaces:**
- Consumes: `richtext.annotations_of`·`_normalize`, guard의 `get`·`role`
- Produces:
  - `suggest.py`(원본 `shared/richtextSuggest.ts`, 순수 함수):
    - `SUGGESTION_KEYS = frozenset({"si", "sr", "sa", "sua", "sug"})`
    - `def suggestion_ids(rt) -> list[str]`, `def accepted_view(rt) -> list`, `def suggestion_signature(rt, id: str) -> str`
    - `def is_suggestion_only_edit(before, after, owns: Callable[[str], bool]) -> bool` — 받아들인 본문(`accepted_view`)이 같고(JSON 비교), 바뀐 제안은 모두 `owns`
    - `def accept_suggestion(rt, id) -> list`, `def reject_suggestion(rt, id) -> list` (테스트와 Task 5 요약 확인용)
    - `def summarize_suggestion(rt, id) -> dict` — `{"kind": "add"|"remove"|"replace"|"format"|"unformat"|"empty", "added", "removed", "format"?, "target"?}`(원자 조각은 `@`)
    - `def suggestion_text(summary: dict) -> str` — 한국어 알림 본문: `replace` → `바꾸기: “{removed}” → “{added}”`, `add` → `추가: “{added}”`, `remove` → `삭제: “{removed}”`, `format`·`unformat` → `서식: “{target}”`, 그 밖 `편집 제안`. 인용한 글은 각 300자까지
  - `guard.py`:
    - `SUGGESTABLE_TYPES = frozenset({"text", "to_do", "header", "sub_header", "sub_sub_header", "header_4", "bulleted_list", "numbered_list"})`
    - `TxGuard.suggested_blocks: set[str]`
    - `async def _suggestion_edit_problem(self, b: dict, a: dict, keys: set[str]) -> str | None | object` — 원본 `suggestionEditProblem` 그대로(`UNDECIDED` 대신 "제안 편집이 아님"을 뜻하는 모듈 상수 `NOT_SUGGESTION`): 키가 `properties`·`discussions`·`last_edited_*` 밖이면 `NOT_SUGGESTION`. `properties`가 없으면 이번 호출에서 제안 편집한 블록의 뒤따르는 `last_edited_*` 손질만 허용. 타입이 `SUGGESTABLE_TYPES`가 아니거나 바뀌면 `"Suggestions are only possible in text, to-do, heading and list blocks"`, `last_edited_by_id`가 본인이 아니면 `"Not allowed"`, 블록부터 페이지까지 60단계 안에 `format.block_locked`면 `"This page is locked"`, `title` 밖 속성이 바뀌면 `"Commenters can only suggest text changes"`, `is_suggestion_only_edit`(소유 = 본인이 만든 `type == "suggestion"` 토론이고 `parent_id`가 그 블록)가 거짓이면 `"Commenters can only suggest edits"`, `discussions`에서 넣거나 뺀 토론이 남의 것이면 `"Not allowed"`. 통과하면 `suggested_blocks`에 넣고 `None`
    - `_decide`의 `block` 분기: `keys == {"discussions"}` 처리 다음, 역할이 `comment_only` 이상 `read_and_write` 미만이면 `_suggestion_edit_problem`을 부르고 `NOT_SUGGESTION`이 아니면 그 값을 돌려준다
  - `comment_fixtures.py`:
    - `def thread_ops(block_id: str, space_id: str, text: list, *, did: str | None = None, cid: str | None = None, dtype: str | None = None, property_id: str | None = None) -> tuple[list[dict], str, str]` — 화면 `comments.tsx`와 같은 연산: 토론 `set`(`parent_table: "block"`, `resolved: False`, `alive: True`, `comments: [cid]`, `type`·`property_id`는 있을 때), 댓글 `set`(`parent_table: "discussion"`, `text`, `alive: True`, `created_time`, `last_edited_time`), 블록 `discussions` `listAfter`. `(ops, did, cid)`
    - `def reply_ops(did: str, space_id: str, text: list, *, cid: str | None = None) -> tuple[list[dict], str]` — 댓글 `set` + 토론 `comments` `listAfter`
    - `async def add_thread(client, block_id, space_id, text, **kw) -> tuple[str, str]` — `apply(client, tx(*ops))`가 200인지 확인
    - `def mention(uid: str) -> list` — `[["‣", [["u", uid]]]]`

- [ ] **Step 1: 실패하는 테스트 작성**
  - `test_suggest.py`(맨 위 주석: `frontend/packages/shared/test/richtextSuggest.test.ts`의 "commenters may only change text through their own suggestions"·"format suggestions apply on accept and vanish on reject" 일부를 옮긴 테스트):
    - `test_suggestion_only_edit`: `before = [["Final paragraph."]]`, `typed = [["Final paragraph."], [" Suggested", [["si", "me1"]]]]`, `owns = lambda i: i == "me1"` → `(before, typed)` 참, `(before, [["Final paragraph!"]])` 거짓, `(typed, accept_suggestion(typed, "me1"))` 거짓, `(typed, reject_suggestion(typed, "me1"))` 참, 같은 것을 `owns=lambda i: False`로 거짓, `(before, [["Final", [["b"]]], [" paragraph."]])` 거짓
    - `test_summarize_and_text`: `[["make this "], ["bold", [["sa", "me4", ["b"]]]]]` → `kind == "format"`, `target == "bold"`, `suggestion_text` → `서식: “bold”`. `[["a"], ["b", [["sr", "x"]]], ["c", [["si", "x"]]]]` → `replace`, `바꾸기: “b” → “c”`. 제안이 없으면 `편집 제안`
    - `test_accept_reject`: `accept_suggestion(typed, "me1") == [["Final paragraph. Suggested"]]`, `reject_suggestion(typed, "me1") == before`
  - `test_comment_rules.py`(`dbws`. u1 개인 페이지 P 아래 텍스트 블록 B. P에 u2 `comment_only`, u3 `reader`를 `add_permissions`로 준다. 이미 있는 guard 규칙을 고정하는 테스트와 새 제안 규칙):
    - `test_commenter_threads`: u2의 `add_thread(B)` → 200, 저장된 토론·댓글 `created_by_id == u2`(클라이언트가 u1을 보내도). u3 → 403. u2의 답글 → 200
    - `test_comment_author_only`: u1의 댓글 본문을 u2가 고침 → 403, 자기 댓글 본문·`edited` → 200, u2가 u1의 댓글 `alive: False` → 403, u1(P 편집자)이 u2 댓글 `alive: False` → 200
    - `test_reactions_own_only`: u2가 u1 댓글 `reactions` `{"👍": [u2]}` → 200, u1의 반응 `{"👍": [u1]}`이 있을 때 u2가 그것을 지움 → 403
    - `test_resolve_and_mute`: u2가 u1의 토론 `resolved`·`resolved_by_id`·`resolved_time` → 200, `muted_user_ids`에 자기 추가 → 200, u1 추가 → 403, u2가 u1의 토론 `alive: False` → 403, 자기 토론 → 200
    - `test_commenter_suggests_only`: u2가 B 제목에 자기 제안 토론(`dtype="suggestion"`, 첫 댓글 `suggestion: True`)을 만들며 B `properties.title`을 `[["첫 줄"], ["추가", [["si", did]]]]`로, `last_edited_by_id: u2` → 200. 그다음 B 제목을 `[["첫 줄!"]]`로 → 403, B `format` 수정 → 403, 페이지 블록(`page` 타입) 제목에 제안 → 403, P `format.block_locked: True`(`set_fields`) 뒤 제안 → 403, 자기 제안 거두기(`si` 조각 지움) → 200, 자기 제안 수락(`si` 주석만 지움) → 403, u1이 만든 제안을 u2가 거둠 → 403. u1(편집자)은 아무 수정이나 200
- [ ] **Step 2: 실패 확인** — `uv run --directory backend python -m pytest -q -p no:cacheprovider tests/test_suggest.py tests/test_comment_rules.py` → `test_suggest.py`는 import 오류, `test_commenter_suggests_only`는 첫 제안이 403으로 FAIL(나머지 규칙 테스트는 이미 통과할 수 있다 — 기존 동작 고정)
- [ ] **Step 3: 구현**
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 전체 백엔드 테스트 PASS(`test_apply_changes.py` 포함)
- [ ] **Step 5: 커밋** — 개발 로그 갱신, 승인 후 `git add backend/app/records/suggest.py backend/app/records/guard.py backend/tests/comment_fixtures.py backend/tests/test_suggest.py backend/tests/test_comment_rules.py docs/agent_dev_log/YYYY-MM-DD.md` → `feat: 댓글 권한자의 제안 편집 쓰기 규칙`

### Task 5: 댓글·답글·반응 알림

**Files:**
- Create: `backend/app/notifications/comments.py`
- Modify: `backend/app/main.py`
- Test: `backend/tests/test_comment_notify.py`

**Interfaces:**
- Consumes: Task 1 `push_notification`·`readable`·`mentioned_user_ids`·`page_id_of`, Task 3 `followers_of`·`find_follow`, Task 4 `summarize_suggestion`·`suggestion_text`, `property_thread_visible`, `effective_role`, `ServerWrite`
- Produces (원본 `comments.ts`):
  - `async def comment_preview(lookup, rt, max_len: int = 200) -> str` — `readable` 결과의 `‣`·`⁍`를 `@`로
  - RPC `notifyComment {commentId, editedMentionsOnly}` → `{"notified": int}`: 댓글이 없거나 `alive is False`면 404 `댓글을 찾을 수 없습니다.`, 작성자가 아니면 403 `내가 쓴 댓글만 알릴 수 있습니다.`, 토론·블록이 없거나 블록을 볼 수 없으면 404(같은 문구). 페이지 = `page_id_of(블록)`. 받는 사람: 댓글 본문 멘션 → `mention`. `editedMentionsOnly`가 참이 아니면 이어서 그 토론에 댓글을 쓴 다른 사람(살아 있는 댓글) → `comment`, 페이지 구독자 중 수준이 `all_comments`·`all_updates`·`important_updates`(설정이 없으면 `all_comments`) → `comment`, 페이지를 만든 사람이 구독 기록이 없으면 → `comment`(먼저 정해진 종류를 덮지 않는다). 본인 제외, `mention`이 아니면 `muted_user_ids`에 있는 사람 제외, 블록을 볼 수 없거나 `property_thread_visible`이 거짓이면 제외. 알림 `{type, navigable_block_id: 블록, actor_id, discussion_id, comment_id, activity}` — 제안(댓글 `suggestion`이 참이고 토론 `type == "suggestion"`이고 첫 댓글)이면 `{"page_id", "text": suggestion_text(summarize_suggestion(블록 제목, 토론 ID)), "kind": "suggestion"}`, 아니면 `{"page_id", "text": comment_preview(본문, 400), "context": comment_preview(토론 context), "kind": "comment" if 첫 댓글 else "reply"}`. `ServerWrite` 한 번
  - RPC `notifyReaction {commentId, emoji}` → `{"notified": 0|1}`: 댓글이 없거나 본인 댓글이면 0. 토론·블록이 없거나, 작성자가 블록을 볼 수 없거나 속성 값을 볼 수 없으면 0. 이모지(64자까지)의 `reactions`에 본인이 없거나 본인이 블록을 볼 수 없으면 0. 아니면 작성자에게 `comment` 알림, `activity = {"page_id", "reaction": 이모지, "text": comment_preview(본문), "kind": "reaction"}`
  - 둘 다 로그인 필요(401)

- [ ] **Step 1: 실패하는 테스트 작성** — `test_comment_notify.py`(`dbws`. 팀 홈 아래 텍스트 블록 B, u2·u3은 editor 멤버. 댓글은 Task 4 `add_thread`·`reply_ops`로 쓴 뒤 RPC를 부른다):
  - `test_new_thread_notifies_creator_and_mentions(hooks)`: u2가 B에 u3 멘션이 든 댓글 → `notifyComment` `{"notified": 2}`. u3 알림 `type == "mention"`, u1(팀 홈을 만든 사람) 알림 `type == "comment"`·`activity.kind == "comment"`·`activity.page_id == 팀 홈`·`activity.text`에 `@이영희`. 방송 origin `None`. u2 알림 없음
  - `test_reply_notifies_participants`: u1이 쓴 토론에 u2가 답글 → u1 `comment`(`kind: "reply"`). u3이 그 뒤 답글 → u1·u2 모두 받음
  - `test_followers_and_levels`: u3이 팀 홈을 `all_comments`로 구독 → u2의 새 댓글에 u3도 받음. u1이 `replies_and_mentions`로 바꾸면 u1은 새 토론에 알림 없음(구독 기록이 있으므로 "만든 사람" 기본도 없음)
  - `test_muted_and_edited_mentions`: u1이 토론 `muted_user_ids`에 자기 → 답글 알림 없음, 그러나 u1 멘션이면 받음. `editedMentionsOnly: true`면 멘션된 사람만
  - `test_comment_notify_skips_no_access`: u1 개인 페이지 P(u2 `comment_only`)에 u2가 u3 멘션 → u3 알림 없음(`{"notified": 1}`, u1만)
  - `test_property_thread_notify_hidden`: 데이터베이스(u1 개인 페이지 아래, 블록에 u2·u3 `reader`) 행의 `pay`(`{"default_access": "none"}`, u2에게만 `reader` 예외) 값 토론에 u2가 u3 멘션 → u3 알림 없음
  - `test_suggestion_notify`: u2(`comment_only`)가 Task 4처럼 제안을 만들고 첫 댓글로 `notifyComment` → u1 알림 `activity == {"page_id": P, "text": "추가: “추가”", "kind": "suggestion"}`
  - `test_notify_comment_author_only`: u3이 u2 댓글로 부름 → 403 `내가 쓴 댓글만 알릴 수 있습니다.`, 없는 ID → 404, 비로그인 → 401
  - `test_notify_reaction_rules`: u2가 u1 댓글에 👍 반응을 저장하고 `notifyReaction` → `{"notified": 1}`, u1 알림 `activity.kind == "reaction"`·`reaction == "👍"`. 반응을 저장하지 않은 이모지 → 0, 자기 댓글 → 0
- [ ] **Step 2: 실패 확인** — `uv run --directory backend python -m pytest -q -p no:cacheprovider tests/test_comment_notify.py` → FAIL
- [ ] **Step 3: 구현**
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 전체 백엔드 테스트 PASS
- [ ] **Step 5: 커밋** — 개발 로그 갱신, 승인 후 `git add backend/app/notifications/comments.py backend/app/main.py backend/tests/test_comment_notify.py docs/agent_dev_log/YYYY-MM-DD.md` → `feat: 댓글·답글·반응 알림`

### Task 6: 본문 @멘션 알림(사람·그룹)

**Files:**
- Create: `backend/app/notifications/mentions.py`
- Modify: `backend/app/main.py`
- Test: `backend/tests/test_mentions.py`

**Interfaces:**
- Consumes: Task 1 `push_notification`·`readable`·`mentioned_user_ids`·`mentioned_group_ids`·`page_id_of`, `effective_role`, `ServerWrite`
- Produces (원본 `mentions.ts`):
  - `MENTION_DEDUPE_MS = 60_000`
  - `async def recent_mention(db, target: str, block_id: str, actor_id: str, since_ms: int) -> bool` — `type == "mention"`이고 세 값이 같고 `created_time > since_ms`인 알림이 있나
  - RPC `notifyMentions {blockId, userIds, groupIds}` → `{"notified": int}`: 블록이 없거나 `alive is False`면 404 `블록을 찾을 수 없습니다.`, 본인 역할이 `read_and_write` 미만이면 403 `이 블록을 편집할 권한이 없습니다.`. 사람: `userIds`(문자열, 중복 제거, 20명) 중 본인이 아니고, 블록의 모든 속성 값에 `["u", id]`로 실제로 있고, 블록을 볼 수 있고, 최근 60초에 같은 멘션 알림이 없는 사람에게 `mention` `{"page_id", "text": readable(제목, 400), "kind": "mention"}`. 그룹: `groupIds`(5개) 중 블록 본문에 `["g", id]`로 있는 그룹의 `member_ids`(500명) 중 본인·이미 본 사람 제외, 같은 조건이면 `mention` `{"page_id", "text", "kind": "group_mention", "group_id", "group_name"}`. `ServerWrite` 한 번

- [ ] **Step 1: 실패하는 테스트 작성** — `test_mentions.py`(`dbws`, 팀 홈 아래 텍스트 블록 B):
  - `test_mention_notifies(hooks)`: u1이 B 제목을 `[["회의 "], ["‣", [["u", u2]]]]`로 저장 → `notifyMentions {blockId: B, userIds: [u2]}` `{"notified": 1}`, u2 알림 `activity == {"page_id": 팀 홈, "text": "회의 @김철수", "kind": "mention"}`, `navigable_block_id == B`
  - `test_mentions_rules`: 본문에 없는 u3을 `userIds`에 넣음 → 0, 본인 → 0, u1 개인 페이지 블록의 u2 멘션 → 0(볼 수 없음), u2(읽기만 가능한 블록)가 부름 → 403, 없는 블록 → 404, 비로그인 → 401
  - `test_mention_once_a_minute`: 같은 호출을 바로 다시 → 0. 저장된 알림의 `created_time`을 61초 전으로 바꾼 뒤(`set_fields`) → 1
  - `test_group_mention`: 그룹 `g1`(`member_ids` = u2, u3, u1)을 만들고(`createGroup` RPC) B 제목에 `["‣", [["g", g1, space]]]` → `{"groupIds": [g1]}` `{"notified": 2}`, 두 알림 `activity.kind == "group_mention"`·`group_name == 그룹 이름`. 본문에 없는 그룹 → 0
- [ ] **Step 2: 실패 확인** — `uv run --directory backend python -m pytest -q -p no:cacheprovider tests/test_mentions.py` → FAIL
- [ ] **Step 3: 구현**
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 전체 백엔드 테스트 PASS
- [ ] **Step 5: 커밋** — 개발 로그 갱신, 승인 후 `git add backend/app/notifications/mentions.py backend/app/main.py backend/tests/test_mentions.py docs/agent_dev_log/YYYY-MM-DD.md` → `feat: 본문 멘션 알림`

### Task 7: 데이터베이스 활동 알림(사람 속성 지정·모든 업데이트 구독)

**Files:**
- Create: `backend/app/notifications/activity.py`
- Modify: `backend/app/records/apply.py` (`_apply_locked`의 저장 직전 단계)
- Test: `backend/tests/test_activity_notify.py`

**Interfaces:**
- Consumes: Task 1 `make_notification`, Task 3 `followers_of`, `apply.Change`(함수 안에서 import), `TxGuard.stored`, `effective_role`, `is_space_member`, `stable` JSON 비교(`guard.same`)
- Produces (원본 `activityNotify.ts`):
  - `IMPORTANT_TYPES = frozenset({"status", "person", "date"})`, `ASSIGN_THROTTLE_MS = 60_000`, `UPDATE_THROTTLE_MS = 300_000`
  - `def person_ids(v) -> list[str]`, `def person_group_ids(v) -> list[str]` — 사람 속성 값의 `u`·`g` 주석
  - `def throttled(key: str, ms: int, now: int) -> bool`, `def reset_throttle() -> None` — 모듈 메모리(1만 개 넘으면 비움, 원본과 같음). 테스트는 매번 비운다
  - `async def activity_notifications(lookup: Lookup, user_id: str, changed: dict[str, "Change"], stored: dict[str, dict | None], now: int | None = None) -> list["Change"]` — `changed`의 행(`block`, `parent_table == "collection"`, `alive`가 거짓 아님)마다 `stored[key]`를 이전 값으로: (1) 스키마의 `person` 속성마다 `notification_mode`(기본 `users`)가 `none`이 아니면 새로 들어간 사람(`users_and_groups`면 새로 들어간 그룹의 공간 멤버도) 중 본인 아님·`lit_user` 있음·행을 볼 수 있음·`assign:{uid}:{row}:{prop}` 60초 안 아님 → `property_mention` `{"page_id": 행, "kind": "property_mention", "property", "property_name", "collection_id"}`. (2) 이전 값이 있으면 바뀐 속성(`title`은 이름 `schema.title.name` 또는 `이름`, 스키마에 없는 키는 뺀다) 목록. 그 행 구독자 중 수준이 `all_updates`이거나(`important_updates`이고 중요 속성이 바뀜), 본인 아님, 행을 볼 수 있음, `update:{uid}:{row}:{actor}` 5분 안 아님 → `page_edit` `{"page_id": 행, "kind": "property_edit", "properties": [{"id", "name"}...10개]}`(`important_updates`면 중요 속성만). 만든 알림을 `Change("notification", rec, space_id)` 목록으로
  - `apply._apply_locked`: `apply_row_defaults` 다음, 모양 검사 전에 `for ch in await activity_notifications(lookup, user_id, changed, guard.stored): changed[f"notification:{ch.record['id']}"] = ch`

- [ ] **Step 1: 실패하는 테스트 작성** — `test_activity_notify.py`(autouse 픽스처로 `reset_throttle()`. 데이터베이스는 팀 홈 아래 — u2·u3 모두 볼 수 있음. 스키마 `title`, `asg`(person, 이름 `담당`), `st`(status), `memo`(text), `due`(date). 행 R):
  - `test_assignment_notifies(hooks)`: u1이 R `asg`를 `person(u2)`로 → u2 `property_mention` 하나, `actor_id == u1`, `activity == {"page_id": R, "kind": "property_mention", "property": "asg", "property_name": "담당", "collection_id": c}`. 잡힌 방송의 변경에 그 알림이 있고 u1의 `applyChanges` 응답 `recordMap`에는 없음
  - `test_assignment_rules`: u1 자신 지정 → 없음, 이미 있던 u2를 두고 u3 추가 → u3만, `notification_mode: "none"` → 없음, 새 행을 `asg = u2`로 만들면 받음(이전 값 없음), `notification_mode: "users_and_groups"`에 그룹(u2·u3) 추가 → 둘 다
  - `test_assignment_needs_access`: 데이터베이스를 u1 개인 페이지 아래로 만들고 u3에게 공유하지 않음 → u3 지정 알림 없음
  - `test_assignment_throttled`: u2를 뺐다 다시 넣음(두 호출) → 알림 하나
  - `test_follow_updates`: u2가 R을 `all_updates`로 구독(`setPageNotifySettings`) → u1이 `memo` 수정 → u2 `page_edit` `properties == [{"id": "memo", "name": <이름>}]`. u3이 `important_updates`로 구독 → `memo` 수정에는 없음, `st` 수정에는 `properties == [{"id": "st", ...}]`만. u2 자신의 수정 → u2 알림 없음
  - `test_follow_updates_throttled`: u1이 R을 연달아 두 번 수정 → u2 알림 하나
  - `test_rejected_call_creates_no_notification`: u3이 읽기만 가능한 데이터베이스(u1 개인 페이지 아래, u3 `reader`)에서 `asg`를 u2로 바꾸고 같은 호출에 허락되지 않는 연산을 섞음 → 403, 저장된 `notification` 없음
- [ ] **Step 2: 실패 확인** — `uv run --directory backend python -m pytest -q -p no:cacheprovider tests/test_activity_notify.py` → FAIL
- [ ] **Step 3: 구현** — 기존 `test_apply_changes.py`·`test_row_defaults.py`가 그대로 통과해야 한다
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 전체 백엔드 테스트 PASS
- [ ] **Step 5: 커밋** — 개발 로그 갱신, 승인 후 `git add backend/app/notifications/activity.py backend/app/records/apply.py backend/tests/test_activity_notify.py docs/agent_dev_log/YYYY-MM-DD.md` → `feat: 데이터베이스 담당자 지정·업데이트 구독 알림`

### Task 8: 멤버 추가 요청 알림

**Files:**
- Modify: `backend/app/members/requests.py` (`requestMembers`, `resolveMemberRequest`, 모듈 docstring), `backend/app/members/common.py` (`space_admins`)
- Test: `backend/tests/test_member_request_notify.py`

**Interfaces:**
- Consumes: Task 1 `push_notification`·`update_notification`·`notifications_by_activity`, `members.common`
- Produces (원본 `notify.ts` `notifyWorkspaceRequest`·`notifyWorkspaceRequestResolved`, `membership.ts` `memberRequestResolved`):
  - `members.common.space_admins(space: dict) -> list[str]` — 역할이 `owner`·`membership_admin`인 `user_permission`의 사용자
  - `requestMembers`: 요청을 저장한 같은 `ServerWrite` 안에서 관리자(요청자 제외, 20명)마다 `space_member_requested` `{"kind": "member", "emails", "request_id_ws": 요청 ID}`(`actor_id` = 요청자). 응답 모양은 그대로
  - `resolveMemberRequest`: 같은 `ServerWrite` 안에서 `notifications_by_activity(db, "request_id_ws", 요청 ID)`마다 `update_notification(..., {"activity": {"status": "approved"|"denied", "resolved_by_id", "resolved_time"}})`, 요청자가 있고 처리한 사람이 아니면 요청자에게 `access_granted` `{"kind": "member_request", "status", "emails"}`. 응답 모양은 그대로

- [ ] **Step 1: 실패하는 테스트 작성** — `test_member_request_notify.py`(`mws`, u2를 editor 멤버로, u3을 `membership_admin`으로 넣고 u4 이메일을 요청):
  - `test_request_notifies_admins(hooks)`: u2의 `requestMembers` → u1(owner)·u3에게 `space_member_requested`, `activity == {"kind": "member", "emails": [u4 이메일], "request_id_ws": 요청 ID}`, `actor_id == u2`. u2에게는 없음. 방송 origin `None`
  - `test_resolve_updates_items`: u1이 승인 → u1·u3 알림 `activity.status == "approved"`·`resolved_by_id == u1`, u2에게 `access_granted` `{"kind": "member_request", "status": "approved", "emails": [...]}`. 거절이면 `denied`
  - `test_admin_own_request_no_self_notice`: u1(owner)이 직접 요청하고 직접 승인 → u1에게 `access_granted` 없음, u3 알림은 `approved`로 바뀜
- [ ] **Step 2: 실패 확인** — `uv run --directory backend python -m pytest -q -p no:cacheprovider tests/test_member_request_notify.py` → FAIL
- [ ] **Step 3: 구현** — 기존 `test_members_requests.py`가 그대로 통과해야 한다
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 전체 백엔드 테스트 PASS
- [ ] **Step 5: 커밋** — 개발 로그 갱신, 승인 후 `git add backend/app/members/requests.py backend/app/members/common.py backend/tests/test_member_request_notify.py docs/agent_dev_log/YYYY-MM-DD.md` → `feat: 멤버 추가 요청을 관리자 받은 편지함으로`

### Task 9: 닫힌 팀스페이스 참여 요청

**Files:**
- Create: `backend/alembic/versions/0006_access_requests.py`
- Create: `backend/app/notifications/requests.py`
- Modify: `backend/app/main.py`, `backend/app/records/handlers.py` (임시 `getMyAccessRequests`·`requestJoinTeam` 지움)
- Modify: `backend/tests/test_pages.py` (`STUB_KEYS`에서 `getMyAccessRequests` 지움), `backend/tests/test_member_refusals.py` (`REFUSALS`에서 `requestJoinTeam` 지움)
- Test: `backend/tests/test_team_requests.py`

**Interfaces:**
- Consumes: Task 1 `push_notification`·`update_notification`·`notifications_by_activity`, `members.team_invite.add_to_team`, Task 8 `space_admins`, `permissions._team_access_type`·`_team_membership`·`is_space_admin`
- Produces (원본 `requests.ts`):
  - 테이블(Alembic `0006`, down_revision `0005`; Core `Table`은 `requests.py`에 두고 `Base.metadata`에 등록): `access_requests(id text pk, kind text not null, target_id text not null, space_id text, requester_id text not null, message text, role text, status text not null, created_time bigint not null, resolved_by text, resolved_time bigint, data jsonb)`, 색인 `(target_id, status)`, `(requester_id, kind, target_id)`
  - `MAX_MESSAGE = 1000`, `MAX_APPROVERS = 20`
  - `async def create_request(db, *, kind, target_id, space_id, requester_id, message, role, data=None) -> dict`, `async def pending_request(db, kind, target_id, requester_id) -> dict | None`, `async def get_request(db, id) -> dict | None`, `async def set_status(db, id, status, by, role) -> None`(`role`은 주어질 때만 바꿈)
  - `async def mark_resolved(w, req, status, by, role) -> None` — `notifications_by_activity(db, "request_id", id)`마다 `{"activity": {"status", "resolved_by_id", "resolved_time", "granted_role"}}`
  - `def team_join_mode(team, space, user_id) -> str` — 원본 `teamJoinMode`(제한 멤버 줄은 그 개념이 생길 때 — 공유 계획): `none`·`member`·`join`(`open`)·`request`(`closed`)
  - `def team_owners(team, space) -> list[str]` — 팀 `owner`들, 없으면 `space_admins`
  - RPC `requestJoinTeam {teamId, message}` → 원본 그대로 `{"requested": True, "requestId"}` | `{"requested": False, "member": True}` | `{"requested": True, "requestId", "already": True}`: 모드 `none`이면 404 `팀스페이스를 찾을 수 없습니다.`, `join`이면 400 `누구나 참여할 수 있는 팀스페이스입니다. 참여를 누르세요.`. 메시지는 다듬어 1000자. 요청을 만들고 소유자(요청자 제외, 20명)에게 `team_join_requested` `{"team_id", "request_id", "kind": "team_join", "message"?, "status": "pending"}`. 요청 저장과 알림은 같은 `ServerWrite`
  - RPC `getMyAccessRequests {spaceId}` → `{"teamIds", "pageIds"}` — 그 공간에서 내가 보낸 `pending` 요청(`team_join`이면 `teamIds`, 나머지 `pageIds`), 최신순 200개
  - RPC `decideAccessRequest {requestId, approve, role}` → `{"status", "requestId", ...}`: 없으면 404 `요청을 찾을 수 없습니다.`. 이미 처리됐으면 `{"status", "role", "requestId", "already": True}`. `team_join`이 아니면 400 `아직 처리할 수 없는 요청입니다.`(공유 계획에서 채움). 팀이 없거나 죽었으면 404 `팀스페이스를 찾을 수 없습니다.`, 팀 소유자·워크스페이스 관리자가 아니면 403 `팀스페이스 소유자만 이 요청에 답할 수 있습니다.`. 거절: 상태 `denied`, `mark_resolved`, `{"status": "denied", "requestId"}`. 승인: 요청자가 공간 멤버가 아니면 400 `이 사람은 더 이상 워크스페이스 멤버가 아닙니다.`, `add_to_team`, 상태 `approved`(역할 `member`), `mark_resolved`, 요청자에게 `team_join_approved` `{"team_id", "kind": "team_join", "request_id_resolved"}`, `{"status": "approved", "requestId"}`. 모두 `ServerWrite` 한 번

- [ ] **Step 1: 실패하는 테스트 작성** — `test_team_requests.py`(`mws`, u2·u3 editor 멤버, u1이 `settings.type = "closed"` 팀 T를 만들어 소유):
  - `test_migration_creates_access_requests(test_database_url_env)`: `upgrade head` 뒤 테이블이 있고 `downgrade base` 성공
  - `test_request_join_team(hooks)`: u2 `requestJoinTeam {teamId: T, message: " 들어가고 싶어요 "}` → `{"requested": True, "requestId"}`, u1에게 `team_join_requested`(`activity.message == "들어가고 싶어요"`, `status == "pending"`), 다시 부르면 `already: True`이고 같은 ID, u2 `getMyAccessRequests` → `{"teamIds": [T], "pageIds": []}`
  - `test_request_join_rules`: 이미 멤버 → `{"requested": False, "member": True}`, 열린 팀 → 400, 비공개(`private`) 팀이나 없는 팀 → 404, u4(비멤버) → 404, 비로그인 → 401
  - `test_approve_join(hooks)`: u1 `decideAccessRequest {approve: true}` → `{"status": "approved", "requestId"}`, 팀 `membership`에 u2 `member`, u2 `space_view.joined_teams`에 T, u1 알림 `activity.status == "approved"`·`granted_role == "member"`, u2에게 `team_join_approved`. 다시 부르면 `already: True`. `getMyAccessRequests`는 빈 목록
  - `test_deny_and_permissions`: u3이 결정 → 403, u1 거절 → `denied`, u2 알림 없음. 없는 ID → 404
- [ ] **Step 2: 실패 확인** — `uv run --directory backend python -m pytest -q -p no:cacheprovider tests/test_team_requests.py tests/test_pages.py tests/test_member_refusals.py` → FAIL
- [ ] **Step 3: 구현**
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 전체 백엔드 테스트 PASS. 개발 DB `upgrade head`(0005 → 0006)
- [ ] **Step 5: 커밋** — 개발 로그 갱신, 승인 후 `git add backend/alembic/versions/0006_access_requests.py backend/app/notifications/requests.py backend/app/main.py backend/app/records/handlers.py backend/tests/test_pages.py backend/tests/test_member_refusals.py backend/tests/test_team_requests.py docs/agent_dev_log/YYYY-MM-DD.md` → `feat: 닫힌 팀스페이스 참여 요청과 받은 편지함 승인`

### Task 10: 예약 작업 실행기

**Files:**
- Create: `backend/alembic/versions/0007_scheduled_jobs.py`
- Create: `backend/app/notifications/scheduler.py`
- Modify: `backend/app/main.py` (수명 주기에서 실행기 켜고 끄기)
- Test: `backend/tests/test_scheduler.py`

**Interfaces:**
- Consumes: `app.db.SessionLocal`, `store.now_ms`
- Produces (원본 `scheduler.ts`):
  - 테이블(Alembic `0007`, down_revision `0006`): `scheduled_jobs(key text pk, kind text not null, run_at bigint not null, payload jsonb not null, attempts int not null default 0, created_time bigint not null)`, 색인 `run_at`
  - `@dataclass class Job: key: str; kind: str; run_at: int; payload: Any; attempts: int; created_time: int`
  - `JobHandler = Callable[[AsyncSession, Any, Job], Awaitable[None]]`, `def register_job_handler(kind: str, fn: JobHandler) -> None`
  - `MAX_KEY = 300`, `MAX_ATTEMPTS = 5`, `POLL_SECONDS = 15`
  - `async def schedule_job(db, kind: str, key: str, run_at: int, payload: Any = None) -> None` — 키로 덮어쓰기(`attempts` 0). 키가 비거나 300자 넘으면 `ValueError`. 커밋하지 않는다(부른 쪽 트랜잭션에 들어간다)
  - `async def cancel_job(db, key)`, `async def cancel_jobs(db, prefix)`, `async def get_job(db, key) -> Job | None`, `async def list_jobs(db, prefix, limit=500) -> list[Job]`
  - `async def run_due_jobs(session_factory, now: int | None = None, limit: int = 200) -> int` — 모듈 `asyncio.Lock`으로 한 번에 한 묶음. `run_at <= now` 작업을 `run_at` 순으로: 처리기가 없으면 남겨 둔다. 세션을 열어 `DELETE ... WHERE key = :k AND run_at = :r`로 가져가고(0행이면 건너뜀 — 그사이 다시 예약됨) 커밋, 같은 세션으로 처리기 실행. 처리기가 예외를 내면 롤백하고 기록한 뒤, 시도 횟수 + 1이 5 미만이고 같은 키가 새로 예약되지 않았으면 `now + 시도²분`으로 다시 넣고 커밋. 실행한 수를 돌려준다
  - `class Scheduler` — `__init__(self, session_factory)`, `start()`(15초마다 `run_due_jobs`를 부르는 태스크 하나, 예외는 기록만), `async stop()`
  - `main.create_app`: `FastAPI(lifespan=...)` — 시작할 때 `Scheduler(SessionLocal).start()`, 끝날 때 `stop()`

- [ ] **Step 1: 실패하는 테스트 작성** — `test_scheduler.py`(`session_factory = async_sessionmaker(test_engine, expire_on_commit=False)`, 처리기는 테스트 안에서 `register_job_handler`로 등록하고 끝나면 지운다):
  - `test_migration_creates_scheduled_jobs(test_database_url_env)`
  - `test_schedule_get_list_cancel`: `schedule_job(db, "t", "a:1", 100, {"x": 1})` 커밋 → `get_job` 값 일치, 같은 키를 200으로 → `run_at == 200`, `list_jobs(db, "a:")` 하나, `cancel_jobs(db, "a:")` 뒤 없음. 301자 키 → `ValueError`
  - `test_run_due_jobs`: `run_at` 100·300 두 작업 → `run_due_jobs(sf, now=200)`이 1, 처리기가 받은 `payload`, 남은 작업은 300 것 하나. 처리기 없는 종류는 남아 있음
  - `test_jobs_survive_and_retry`: 늘 실패하는 처리기 → 첫 실행 뒤 작업이 남고 `attempts == 1`, `run_at == now + 60_000`. 다섯 번째 실패 뒤 없음. 처리기 안에서 같은 키를 다시 예약하면 그 예약이 남는다(재시도로 덮지 않음)
  - `test_scheduler_loop(monkeypatch)`: `POLL_SECONDS = 0.01`로 `Scheduler(sf).start()` → 지난 작업이 실행되고 `stop()`이 끝난다
- [ ] **Step 2: 실패 확인** — `uv run --directory backend python -m pytest -q -p no:cacheprovider tests/test_scheduler.py` → FAIL
- [ ] **Step 3: 구현**
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 전체 백엔드 테스트 PASS(실행기가 테스트 중에 켜지지 않는지: `test_health.py` 등이 그대로 통과). 개발 DB `upgrade head`(0006 → 0007)
- [ ] **Step 5: 커밋** — 개발 로그 갱신, 승인 후 `git add backend/alembic/versions/0007_scheduled_jobs.py backend/app/notifications/scheduler.py backend/app/main.py backend/tests/test_scheduler.py docs/agent_dev_log/YYYY-MM-DD.md` → `feat: 재시작에도 남는 예약 작업 실행기`

### Task 11: 리마인더(본문 @리마인더·데이터베이스 날짜 알림)

**Files:**
- Create: `backend/alembic/versions/0008_reminder_log.py`
- Create: `backend/app/notifications/reminders.py`
- Modify: `backend/app/records/apply.py` (저장 직전 단계에 `sync_reminders`), `backend/app/members/people.py` (`effective_time_zone`의 `default`), `backend/app/main.py`
- Test: `backend/tests/test_reminders.py`

**Interfaces:**
- Consumes: Task 10 `schedule_job`·`cancel_job`·`list_jobs`·`get_job`·`register_job_handler`, Task 1 `push_notification`·`readable`·`mentioned_user_ids`·`page_id_of`, `effective_time_zone`, `ServerWrite`
- Produces (원본 `reminders.ts`):
  - 테이블(Alembic `0008`, down_revision `0007`): `reminder_log(key text, fire_at bigint, fired_time bigint not null, PK(key, fire_at))`
  - `people.effective_time_zone(settings: dict, default: str = "UTC") -> str`
  - `DEFAULT_TIME_ZONE = "Asia/Seoul"`, `UNITS = frozenset({"minute", "hour", "day", "week"})`, `PAST_GRACE_MS = 60_000`
  - `@dataclass(frozen=True) class FoundReminder: key: str; prop: str; date: dict`
  - `def reminders_in(block: dict | None, defaults: dict[str, dict] | None = None) -> list[FoundReminder]` — 모든 속성의 `["d", {...}]` 주석 중 `start_date`가 문자열이고 `reminder`가 올바르거나(단위가 `UNITS`), `reminder`가 없고(`None` 포함) 그 속성의 기본 리마인더가 있으면 그것. 키 `reminder:{block_id}:{sha1(JSON[prop, start_date, start_time|None, time_zone|None, unit, value|0, time|None])[:16]}`(JSON은 `separators=(",", ":")`, `ensure_ascii=False`)
  - `async def default_reminders(lookup, block) -> dict[str, dict]` — 행이면 그 collection의 `date` 속성 `default_reminder`
  - `def zoned_time_to_utc(y, mo, d, h, mi, tz: str) -> int` — `ZoneInfo`로 연 벽시계 시각의 UTC ms, 시간대가 잘못되면 `UTC`
  - `def reminder_fire_time(date: dict, owner_tz: str) -> int | None` — 원본 그대로: 시간대 = `date.time_zone` → `reminder.defaultTimeZone` → `owner_tz`. `minute`·`hour`는 사건 시각(`start_time`, 없으면 00:00)에서 `value`(0~10,000)만큼 앞, `day`·`week`는 그만큼 앞 날의 `reminder.time` → `start_time` → 09:00
  - `def date_text(date: dict) -> str` — `2026년 12월 10일`, 시각이 있으면 ` 오전 9:00`·` 오후 2:30`
  - `async def sync_reminders(lookup, db, user_id: str, changed: dict, stored: dict, now: int | None = None) -> None` — 저장 직전 단계: collection의 날짜 기본 리마인더가 바뀌었으면 그 행들(살아 있는 것 5,000개)을 다시 맞춘다. 블록은 지금 값이나 이전 값의 `properties`에 `"reminder"`가 들어 있거나 기본 리마인더가 있는 행일 때만: 없어진 키는 `cancel_job`, 블록이 `alive is False`면 `reminder:{id}:` 모두 취소, 남은 것은 기존 작업의 주인(없으면 `user_id`)의 시간대(`effective_time_zone(user_settings, DEFAULT_TIME_ZONE)`)로 시각을 계산해 같은 시각이면 그대로, `reminder_log`에 이미 있으면 건너뜀, `now - 60초`보다 이르면 취소, 아니면 `schedule_job(db, "reminder", key, fire_at, {"blockId", "key", "ownerId", "fireAt"})`
  - `apply._apply_locked`: 활동 알림 다음, 모양 검사 전에 `await sync_reminders(lookup, db, user_id, changed, guard.stored)`
  - 작업 처리기 `"reminder"`(`register_job_handler`, 모듈을 `main.py`에서 import): `async def fire_reminder(db, payload, job) -> int` — 블록이 살아 있고 그 키의 리마인더가 아직 있고 블록부터 페이지까지 휴지통에 없을 때만. `reminder_log`에 기록. 받는 사람: 행이 아니면 그 속성 본문에 멘션된 사람(있는 계정), 없으면 주인(`ownerId`, 계정이 없으면 `last_edited_by_id`). 블록을 볼 수 있는 사람마다 `reminder` `{"page_id", "kind": "reminder", "reminder_key", "property", "property_name"(행일 때), "text"(행이 아닐 때 `readable(값, 300)`), "date", "date_text"}`(`actor_id` = 주인). `ServerWrite` 한 번

- [ ] **Step 1: 실패하는 테스트 작성** — `test_reminders.py`:
  - `test_reminder_fire_time`: `{"start_date": "2026-12-10", "reminder": {"unit": "day", "value": 1}}`·`"Asia/Seoul"` → `1796774400000`(12-09 09:00 KST). `{"start_date": "2026-12-10", "start_time": "14:30", "time_zone": "UTC", "reminder": {"unit": "minute", "value": 15}}`·`"Asia/Seoul"` → `1796912100000`. `{"start_date": "2026-12-10", "reminder": {"unit": "week", "value": 1, "time": "08:00"}}`·`"Asia/Seoul"` → `1796252400000`. `{"start_date": "2026-12-10", "reminder": {"unit": "minute", "value": 0}}`·`"Asia/Seoul"` → `1796828400000`. 날짜 모양이 틀리면 `None`
  - `test_date_text`: `{"start_date": "2026-12-10"}` → `2026년 12월 10일`, `start_time: "14:30"` → `2026년 12월 10일 오후 2:30`, `"00:05"` → `오전 12:05`
  - `test_reminders_in_keys`: 같은 값이면 같은 키, `value`가 바뀌면 다른 키, `defaults={"due": {"unit": "day", "value": 0}}`인 행의 `due` 날짜(리마인더 없음)에 하나, `reminder`가 잘못된 단위면 없음
  - `test_sync_schedules_and_cancels`: u1이 팀 홈 아래 텍스트 블록에 미래 날짜(`now + 1일`) 리마인더 주석을 저장 → `list_jobs(db, "reminder:{B}:")` 하나, `payload.ownerId == u1`. 리마인더를 지운 제목 저장 → 없음. 다시 넣고 블록 `alive: False` → 없음. 1시간 전 시각 리마인더 → 예약 없음
  - `test_rejected_call_schedules_nothing`: 리마인더를 넣는 연산과 거절되는 연산을 한 호출로 → 403, 작업 없음
  - `test_row_default_reminder`: 날짜 속성 `due`에 `default_reminder`가 있는 데이터베이스의 행에 미래 날짜 → 작업 하나. u1이 기본값을 지우는 `schema` 수정 → 작업 없음
  - `test_fire_reminder(hooks)`: 예약된 작업을 `run_due_jobs(sf, now=fire_at)` → u1에게 `reminder` 알림 하나, `activity.kind == "reminder"`·`date_text`·`text`. `reminder_log`에 기록. 같은 리마인더를 다시 저장해도 다시 예약되지 않음(`test_fired_once`로 따로 두어도 된다)
  - `test_reminder_recipients`: 블록에 u2 멘션과 리마인더 → u2만 받음(주인 u1은 받지 않음). u1 개인 페이지의 블록에 u2 멘션 → 볼 수 없으니 아무도 받지 않음(멘션된 사람이 있으면 주인으로 대신하지 않는다 — 원본과 같음). 데이터베이스 행 리마인더 → 주인만, `property_name` 있음
- [ ] **Step 2: 실패 확인** — `uv run --directory backend python -m pytest -q -p no:cacheprovider tests/test_reminders.py` → FAIL
- [ ] **Step 3: 구현** — 기존 `test_people.py`가 그대로 통과해야 한다(`effective_time_zone` 기본값 `UTC` 유지)
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 전체 백엔드 테스트 PASS. 화면 테스트 `pnpm --dir frontend/apps/web test`와 `pnpm --dir frontend/apps/web typecheck`도 PASS(화면 코드는 바꾸지 않았음을 확인). 개발 DB `upgrade head`(0007 → 0008)
- [ ] **Step 5: 커밋** — 개발 로그 갱신, 승인 후 `git add backend/alembic/versions/0008_reminder_log.py backend/app/notifications/reminders.py backend/app/records/apply.py backend/app/members/people.py backend/app/main.py backend/tests/test_reminders.py docs/agent_dev_log/YYYY-MM-DD.md` → `feat: 리마인더 알림`

### Task 12: 브라우저로 두 계정 확인과 기록

**Files:**
- Modify: `docs/agent_dev_log/<작업한 날짜>.md`
- (확인 중 문제가 나오면 해당 Task로 돌아가 테스트부터 추가해 고친다)

진행자가 직접 한다. 개발 DB를 `0008`까지 올리고(`uv run --directory backend python -m alembic upgrade head`), 백엔드를 다시 켠 뒤 `.claude/launch.json`의 `api`·`web`으로 띄워 `localhost:5173`에서 본다(3001은 빌드본이라 `pnpm build` 전에는 바뀐 화면이 없다). 쿠키를 나누려고 관리자 `admin@example.com`은 `localhost:5173`, 홍길동 `hong@example.com`은 `127.0.0.1:5173`을 쓴다. 비밀번호는 `backend/.env`의 `SAMPLE_USER_PASSWORD`. 홍길동은 관리자 워크스페이스 멤버다(11-30 로그). 화면 문구는 대부분 영어다(바꾸지 않음). 실시간 확인은 두 창 모두 새로고침하지 않은 상태에서 1초 안에 보이는지로 본다.

- [ ] **Step 1: 댓글**
  - [ ] 관리자가 팀 홈 페이지 댓글(제목 아래), 블록 댓글, 글자 선택 인라인 댓글을 달면 홍길동 창에 바로 보이고, 홍길동의 답글·반응·수정·삭제도 관리자 창에 바로 보인다
  - [ ] 해결하면 열린 목록에서 사라지고 해결됨 목록에 남으며 다시 열 수 있다. "답글 알림 끄기"가 저장된다(새로고침 뒤에도)
  - [ ] 데이터베이스 행의 속성 값 댓글이 달리고, 그 속성을 "접근 없음"으로 바꾸면 홍길동 화면에서 그 댓글이 보이지 않는다
- [ ] **Step 2: 받은 편지함**
  - [ ] 관리자가 댓글에 홍길동을 멘션하면 홍길동 사이드바 받은 편지함 숫자가 새로고침 없이 오르고, 받은 편지함에 "tagged you"와 인용이 나오며, 그 자리에서 답글을 달 수 있다
  - [ ] 관리자가 만든 페이지에 홍길동이 댓글을 달면 관리자가 받고, 그 토론을 열면 받은 편지함 항목이 읽음이 된다. "Mark as unread"로 다시 안 읽음
  - [ ] 항목별 읽음·안 읽음·보관, 더보기의 "Clear all unread"·"Archive read"·"Archive all", 필터(안 읽음·보관·유형), "All workspace updates"가 된다
  - [ ] 반응(👍)은 댓글 작성자에게 반응 알림으로 간다
- [ ] **Step 3: 본문 멘션과 알림 받기**
  - [ ] 본문에 `@홍길동`을 넣으면 홍길동이 받고, 같은 멘션을 지웠다 다시 넣어도 1분 안에는 하나만 온다. 그룹 멘션도 그룹 멤버에게 간다
  - [ ] 페이지 ••• › Notify me를 "Replies and mentions"로 바꾸면 그 페이지의 새 토론 알림이 오지 않는다. 받은 편지함 항목의 종 아이콘으로도 바뀐다
  - [ ] 데이터베이스 행에서 담당자(사람 속성)에 홍길동을 넣으면 홍길동이 "tagged you in" + 속성 이름 알림을 받는다. 속성 메뉴 Notifications를 "None"으로 하면 오지 않는다
  - [ ] 홍길동이 행을 "All updates"로 구독하면 관리자의 속성 수정이 "changed a property" 알림으로 오고, "Important"면 상태·사람·날짜 변경만 온다
- [ ] **Step 4: 제안 편집(관리자 개인 페이지를 홍길동에게 "댓글 가능"으로 공유 — 공유 메뉴가 아직 열리지 않으면 개발자 도구나 `set_fields`와 같은 방법으로 권한을 넣는다)**
  - [ ] 홍길동이 제안 모드로 글을 고치면 저장되고 관리자 창에 제안 표시와 받은 편지함 "proposed edits"가 보인다. 관리자가 수락·거절하면 두 창 모두 맞게 바뀐다
  - [ ] 홍길동이 제안 모드 밖에서 글을 직접 고치면 저장이 거절되어 되돌려진다
- [ ] **Step 5: 요청**
  - [ ] 홍길동이 설정 › 멤버에서 멤버 추가를 요청하면 관리자 받은 편지함에 Approve·Deny가 나오고, 승인하면 "Approved by …"로 바뀌며 홍길동이 결과 알림을 받는다
  - [ ] 관리자가 닫힌 팀스페이스를 만들고 홍길동이 "Request"를 누르면 관리자가 받은 편지함에서 승인하고, 홍길동 사이드바에 그 팀이 나타나며 "invited you into" 알림이 온다
- [ ] **Step 6: 리마인더**
  - [ ] 본문에서 `@remind`로 2~3분 뒤 시각을 넣으면 그 시각(15초 안팎)에 받은 편지함 "Reminder" 알림이 온다. 같은 블록에 `@홍길동`이 있으면 홍길동이 받는다
  - [ ] 백엔드를 껐다 켜도 예약한 리마인더가 실행된다. 리마인더를 지우면 오지 않는다
  - [ ] 데이터베이스 날짜 속성의 Notifications(기본 리마인더)를 켜면 행의 날짜에 맞춰 온다
- [ ] **Step 7: 결과 기록** — 개발 로그에 확인 결과(되는 것, 안 되는 것, 미검증), 화면에서 본 오류·영어 문구, 남은 일(아래 "다른 계획으로 넘긴 것")을 적는다
- [ ] **Step 8: 커밋** — 승인 후 `git add docs/agent_dev_log/YYYY-MM-DD.md` → `docs: 댓글·알림 확인 결과 기록`

---

## 다른 계획으로 넘긴 것

- **공유:** 페이지 접근·편집 요청(`requestPageAccess`, `getPageAccessState`), 게스트·제한 멤버 초대 요청(`requestGuestInvite`, `requestRestrictedMemberAccess`), 설정 › 요청(`getWorkspaceRequests`), `decideAccessRequest`의 `page_access`·`page_edit`·`guest_invite`와 승인된 요청의 역할 바꾸기("Change"), 페이지 공유 초대 알림(`invitePagePermissions`의 `invite`), 게스트 멤버십 요청(`membership.ts`), 제한 멤버 개념(`team_join_mode`의 제한 멤버 줄), 승인자 계산(`pageApprovers`).
- **기록·휴지통:** 페이지 업데이트 패널 `getPageUpdates`(편집 활동·스냅샷 비교와 댓글 항목 — 지금은 알 수 없는 요청이라 화면이 "No recent updates"를 보인다), `getFeedViews` 실제.
- **자동화(계획 미정):** 자동화 알림(`automation`), 버튼 알림.
- **가져오기·내보내기:** 내보내기 완료 알림(`export_completed`).
- **검증·위키(계획 미정):** `verification_expired` 알림.
- **배포:** 요청 횟수 제한(워크스페이스 밖 사람의 댓글 알림, 팀 참여 요청, 접근 요청), 여러 워커로 늘릴 때 예약 작업 실행기 하나만 돌게 하기(지금은 워커 1개 전제)와 메모리 기반 알림 간격(활동 알림)의 공유.
- **하지 않음:** 알림 메일·요약 메일(`notification-email`, `digests.ts`, 메일 발송 수단 없음), 에이전트 멘션(`checkAgentMention` — 0.1 결정대로 AI 숨김), 개발용 `createTestNotification`·`devRunScheduler`·`getPageReminders`, 화면이 부르지 않는 `getPageDiscussions`·`markNotificationsRead`·`setNotificationsRead`·`archiveInboxItems`·`getNotifications`·`notifyMention`·`getAccessRequest`.
