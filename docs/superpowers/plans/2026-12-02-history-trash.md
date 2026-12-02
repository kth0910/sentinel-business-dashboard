# 기록·휴지통 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

> **진행자 메모(2026-12-02):** 병렬 에이전트 `history-trash`가 워크트리에서 만든 계획이다. 공유 계획(`2026-12-01-sharing.md`)과 업로드 계획(`2026-12-01-uploads.md`)이 끝난 main(`4e2336c`)에서 갈라졌다. 마이그레이션은 `0013_page_history.py`(revision `"0013_page_history"`, down_revision `"0012_file_refs"`) 하나이며, 다른 병렬 계획과 병합할 때 진행자가 번호와 순서를 다시 잇는다.

**Goal:** 페이지 기록과 휴지통이 서버와 함께 원본처럼 동작하게 한다. 고칠 때마다 누가·언제·무엇을 바꿨는지 남고(스펙 5.3), `•••` › 버전 기록에서 이전 버전을 열어 보고 이름을 붙이고 복원할 수 있으며, 오른쪽 패널 "업데이트·분석"에 편집·댓글·공유 변경과 조회 수가 보이고, 휴지통 목록에서 찾아 영구 삭제할 수 있다. 기록은 무한히 자라지 않게 정리한다.

**Architecture:** 새 패키지 `backend/app/history/`. (1) **저장소**(`store.py`, 마이그레이션 `0013`): 레코드가 아닌 표 넷 — `page_snapshots`(페이지 버전: 페이지 하위 블록과 데이터베이스), `page_activity`(사람·페이지별 편집 묶음과 공유 변경), `snapshot_bookmarks`(사람별 버전 이름), `page_views`(조회 기록). (2) **쌓기**(`record.py`): `apply_transactions`의 저장 직전(같은 DB 트랜잭션, 거절된 호출은 아무것도 남기지 않음)에 `note_history`가 바뀐 레코드가 속한 페이지마다 활동 줄을 쓰고(5분 안의 같은 사람 편집은 한 줄로 묶음), 그 페이지에 아직 버전으로 남지 않은 편집이 있고 마지막 편집 뒤 1분이 지났거나 편집 묶음이 시작된 지 10분이 지났으면 **저장 전 상태**를 버전으로 남긴다. 권한 필드만 바뀐 페이지는 "공유 변경" 활동으로 따로 쓴다. (3) **읽기·복원**(`access.py`, `versions.py`): 원본 `versionAccess.ts`처럼 지금 읽을 수 없는 하위 페이지·블록·데이터베이스 행을 빼고, 복원은 `apply_as_user`(guard 전체 검사와 파일 참조 검사)로 쓴다. (4) **업데이트·분석**(`updates.py`): `getPageUpdates`(편집 묶음마다 앞뒤 버전의 차이, 댓글, 공유 변경), `getPageStats`, `recordPageView`. (5) **휴지통**(`trash.py`): `getTrashFiltered`, `deleteBlocksPermanently`(레코드·검색 색인·백링크·파일 참조·기록 표를 한 트랜잭션에서 지움). (6) **정리**(`retention.py`): 매일 한 번 예약 작업이 오래된 버전·활동·조회 기록을 지운다.

**Tech Stack:** Python 3.15, FastAPI, SQLAlchemy 2.0 async + psycopg 3, PostgreSQL 17(JSONB), pytest. 화면은 기존 React 19 + Vite. 화면 수정은 Task 3(업데이트 패널의 공유 변경 항목)뿐이다.

**Spec:** `docs/superpowers/specs/2026-11-25-daily-report-dashboard-design.md` 0장~0.3장, 5.3 "고칠 때마다 기록을 남긴다: 누가, 언제, 무엇을 바꿨는지. 이전 버전을 열어 볼 수 있다(litpage 화면의 버전 기록 기능을 쓰고, 기록 저장은 Python 서버에서 구현)", 0.2 계획 순서의 "기록·휴지통".

**범위:** 원본 순서의 일곱 번째 묶음 "기록·휴지통". 원본 서버 `apps/server/src/history.ts`(스냅샷·활동), `versionAccess.ts`, `api/modules/pages.ts`(`getVersionHistory`, `getVersionPreview`, `restoreVersion`, `bookmarkVersion`, `getPageUpdates`, `getPageStats`, `recordPageView`, 버전 복원의 데이터베이스 부분), `api/modules/trash.ts`(`getTrashFiltered`), `api/handlers.ts`(`deleteBlocksPermanently`), `api/modules/workspace.ts`(`getRecentlyLeft` — 아래 결정으로 만들지 않음). 화면 호출은 `frontend/apps/web/src`의 `features/page/VersionHistory.tsx`·`RightPanel.tsx`·`PageView.tsx`(`recordPageView`, 휴지통 배너의 영구 삭제), `features/shell/TrashModal.tsx`, `features/settings/sections/people.tsx`(`RecentlyLeftTab`)에서 확인했다.

**참고 원본(포팅 기준):** litpage f55fead, 저장소 밖 `litpage-ref`(읽기만, 실행·설치 금지).

## 이번 계획의 결정 [제안]

- **버전은 "저장 전 상태"로 남긴다(원본과 방식이 다름, 결과는 같음).** 원본은 저장 경로에서 10분마다 한 번(저장 뒤 상태), 그리고 15초마다 도는 타이머가 마지막 편집 1분 뒤 버전을 남긴다(편집 중에는 1분에 하나). 이 서버는 타이머 없이, 쓰기가 들어올 때 그 페이지의 마지막 편집 뒤 1분이 지났거나(= 앞 편집 묶음이 끝났음) 마지막 버전 뒤 편집 묶음이 시작된 지 10분이 지났으면 **이번 쓰기를 저장하기 전 상태**를 버전으로 남긴다(버전 시각 = 그 상태를 만든 마지막 편집 시각). 처음 기록되는 페이지는 편집 전 상태를 기준 버전으로 하나 남긴다. 마지막 편집 묶음은 버전 기록을 열 때(`getVersionHistory`, 원본과 같음) 또는 다음 편집 때 버전이 된다. 이유: 워커 하나에서 15초 타이머가 모든 최근 페이지를 읽지 않아도 되고, 편집 묶음마다 정확히 한 버전이 남아 "누가 무엇을 바꿨는지"가 섞이지 않는다(원본의 저장 뒤 10분 버전은 다음 사람의 첫 편집이 앞사람 버전에 섞인다). 내용이 마지막 버전과 같으면(되돌리기 등) 남기지 않는다(원본 `snapshotIfChanged`).
- **버전에 담는 것과 상한(원본 기준, 블록 수만 낮춤).** 페이지의 살아 있는 하위 블록(하위 페이지 안으로는 내려가지 않음, `content`에 적혀도 부모를 되가리키는 것만), 페이지가 보여 주는 데이터베이스 20개까지(보기, 이 페이지가 가진 데이터 소스면 그 속성과 행 1,000개까지의 속성 값 — 행 본문 제외). 원본은 블록 50,000개까지 담지만 이 서버는 **블록 5,000개**를 넘는 페이지의 버전을 남기지 않는다(로그만). 한 호출이 여러 페이지를 건드리면 버전은 **20개 페이지**, 활동 줄은 **200개 페이지**까지만 쓴다(한 번의 큰 호출로 서버를 붙잡지 못하게). 블록은 단계마다 한 번에 읽는다(블록마다 질의하지 않음).
- **공유 변경도 페이지 기록에 남긴다(원본에 없음, 공유 계획에서 넘어옴).** 원본은 공유 변경을 감사 기록(`audit()`)에만 남기고 이 저장소는 감사 기록을 옮기지 않기로 했다. 대신 `applyChanges` 경로(공유 메뉴의 역할 바꾸기·빼기, `invitePagePermissions`·`restrictPageAccess`·`restoreInheritedAccess`·요청 승인이 쓰는 `apply_as_user` 포함)에서 블록의 `permissions`·`permissions_unlinked`가 바뀌면 활동 종류 `permissions`로 바뀐 항목(사람·그룹·워크스페이스·팀, 이전 역할 → 새 역할, 상속 끊기·되살리기)을 남기고, `getPageUpdates`가 `kind: "permissions"` 항목으로 보낸다. 화면 `RightPanel.tsx`에 그 항목 표시를 더한다. 서버 정리 쓰기(`ServerWrite`: 게스트 빼기 등)는 기록하지 않는다(남은 일).
- **버전 미리보기·업데이트는 지금 권한으로 가린다(원본 `versionAccess.ts`, 한 군데 더 엄격).** 지금 읽을 수 없는 하위 페이지, 데이터베이스 행(행 단위 규칙), 볼 수 없는 속성 값은 빠진다. 원본은 하위 페이지만 보지만, 이 서버는 **지금도 있는 일반 블록이 다른 곳으로 옮겨져 지금 읽을 수 없으면** 그 블록도 빼고(이동으로 비공개가 된 내용), 복원도 그 블록을 건드리지 않는다.
- **복원은 `apply_as_user`로 쓴다(원본과 같은 연산).** guard 전체 검사와 새 파일 참조 검사를 지나므로 복원으로 권한·잠금·속성 규칙을 우회할 수 없다. 원본처럼 페이지의 위치·공유·댓글·잠금은 지금 값을 지키고, 행 페이지의 값은 복원하는 사람이 편집할 수 있는 속성만 버전 값으로 돌린다(`restorableProperties`). 데이터베이스는 전체 권한이 있고 잠기지 않은 것만 따로 복원한다(하나가 거절돼도 나머지는 남음, 응답 `databasesUnchanged`). 거절된 페이지 쓰기는 403(`이 작업을 할 권한이 없습니다.` 또는 파일 문구)이다.
- **휴지통 목록은 편집 권한(`read_and_write`) 이상인 페이지만(원본은 `none`이 아니면 모두).** 휴지통에서 할 수 있는 일(복원·영구 삭제)이 모두 편집 권한이 필요하고, 업로드 계획이 "휴지통의 파일은 `read_and_write` 이상"으로 정했다. 경로(브레드크럼)의 조상 중 지금 읽을 수 없는 것은 제목을 비운다(공유 메뉴와 같은 규칙, 원본은 제목이 샌다).
- **영구 삭제는 페이지급 블록만, 지운 것을 남김없이(원본보다 넓게).** 원본은 휴지통에 든 블록과 그 하위 블록 레코드·검색 색인만 지운다. 이 서버는 페이지(`page`, `collection_view_page`)만 받고(문단 등은 조용히 건너뜀), 하위 블록과 함께 그 블록들이 가진 데이터 소스·행(과 행의 하위 블록)·보기·댓글 토론·댓글 레코드, 검색 색인·백링크 줄, **파일 참조(`file_refs`)**(업로드 계획에서 넘어옴: 같은 레코드 ID를 다시 쓰면 옛 참조가 되살아나는 것 방지), 그 페이지들의 버전·활동·버전 이름·조회 기록을 한 트랜잭션에서 지운다(레코드 쓰기 잠금). 상한 50,000개. 권한은 원본대로 전체 권한(`editor`)이거나 편집 권한이면서 만든 사람. 지운 레코드는 방송하지 않는다(원본과 같음).
- **기록 보관·정리(원본에 없음 — 원본은 버전·활동을 지우지 않는다).** 매일 한 번(예약 작업 `history-retention`) 다음을 지운다. 버전: 7일이 지난 것은 페이지마다 하루(한국 시간)에 마지막 하나만, 90일이 지난 것은 모두. 다만 페이지의 가장 최근 버전과 누군가 이름을 붙인 버전은 남긴다. 페이지마다 최근 1,000개를 넘는 버전도 지운다(이름 붙인 것 제외). 활동·조회 기록은 365일. 버전 이름은 버전과 함께 지워진다. 페이지 레코드가 없어진(영구 삭제·워크스페이스 삭제) 페이지의 기록도 이때 지운다(구현 중 더함). 댓글 토론 목록(`discussions`)만 바뀐 쓰기는 편집 활동으로 남기지 않는다(댓글은 업데이트에 따로 나옴, 구현 중 더함). 노션 Plus 요금제의 버전 기록 30일보다 길게 잡았다(지난 업무보고를 몇 달 뒤 다시 볼 수 있게).
- **휴지통 자동 비우기(30일)와 영구 삭제 전 사본 보관(`retained_pages`)은 이번에 만들지 않는다(원본과 다름).** 원본은 매일 휴지통에서 30일 지난 페이지를 영구 삭제하고 그 사본을 30일 더 둔다(엔터프라이즈 소유자만 복원). 사람이 고르지 않은 영구 삭제를 서버가 저절로 하는 것은 사용자 확인 뒤에 넣는다. 그동안 휴지통 배너의 "N일 뒤 영구 삭제" 문구는 지켜지지 않는다(아래 "사용자 확인").
- **`getRecentlyLeft`(설정 › 사람 › 최근 나간 사람)는 만들지 않는다.** 원본에서 엔터프라이즈 전용이고(화면 탭이 `owner && enterprise`일 때만 보이며 이 저장소의 워크스페이스는 모두 `plus`), 나간 시각을 원본은 감사 기록(`audit_log`)에서 읽는데 이 저장소에는 없다. 퇴사자의 개인 페이지 넘기기가 필요하면 계정·관리자 계획과 함께 정한다(아래 "사용자 확인").
- **조회 기록(`recordPageView`)을 이번에 만든다(분석 탭이 읽는 값).** 지금은 `{"recorded": False}`만 돌려주는 자리표시다. 원본처럼 읽을 수 있는 페이지만, 같은 사람·페이지는 30분에 한 번, 워크스페이스 설정 `page_view_analytics`가 `False`면 남기지 않는다. 공개 페이지 조회(`public`)는 공유 계획 결정대로 없으므로 로그인한 사람만 남긴다.
- **서버가 새로 내는 오류 문구는 한국어다.** 화면의 버전 기록·휴지통 문구 상당수가 영어지만(가져온 화면 전체의 문제) 이번에는 새 공유 변경 항목만 한국어로 쓴다.

## Global Constraints

- 화면에 새로 보이는 문구와 서버 오류 메시지는 모두 한국어. 제품 이름은 `CoolNotion!`. 제목 없는 페이지 이름은 `제목 없음`.
- Python 3.15 시스템 인터프리터, uv `python-preference = "only-system"`. **새 Python 패키지는 넣지 않는다.** 실행 파일 호출이 막히므로 항상 `python -m` 형식을 쓴다.
  - 백엔드 테스트: `uv run --directory backend python -m pytest -q -p no:cacheprovider` (파일 하나만이면 뒤에 `tests/test_x.py`)
  - 화면 테스트: `pnpm --dir frontend/apps/web test`, 타입 검사: `pnpm --dir frontend/apps/web typecheck`
  - 병렬 작업 중에는 공유 DB(5432)를 쓰지 않고 자기 임시 클러스터를 `TEST_DATABASE_URL`·`DATABASE_URL`로 지정한다.
- 사람은 계정 ID(`users.id` = `lit_user` ID)로 구분한다. 활동의 `user_id`, 버전의 `author_ids`, 버전 이름·조회 기록의 `user_id`는 모두 계정 ID다.
- 원본 프로토콜과 같은 모양: RPC는 `POST /api/rpc/{name}`, 각 RPC의 응답 최상위 키는 Task마다 적은 원본 값 그대로. 레코드 맵은 `RecordMapBuilder`로 만든다(이메일 가리기·속성 가리기가 그대로 적용됨).
- 레코드 쓰기 통로는 둘뿐이다. 복원(사용자를 대신하는 쓰기)은 `app.databases.common.apply_as_user`, 영구 삭제는 레코드 쓰기 잠금(`WRITE_LOCK_KEY`)을 잡은 한 트랜잭션. 기록 표(레코드가 아님)는 `app.history` 패키지만 쓴다. RPC 처리 함수에서 `put_record`·`seed.save`를 직접 부르지 않는다.
- 권한은 서버가 확인한다. 오류는 기존 클래스로: 401 `UnauthorizedError("로그인이 필요합니다.")`, 400 `ValidationError`, 403 `PermissionDenied`, 404 `NotFoundError`. 읽을 수 없는 페이지와 없는 버전은 모두 404 `페이지를 찾을 수 없습니다.`/`버전을 찾을 수 없습니다.`.
- 기존 규칙을 깨지 않는다: 같은 워크스페이스 멤버가 아닌 사람에게는 `lit_user.email`을 빼고 보낸다(`RecordMapBuilder`), 속성 권한 가리기, 파일 내려받기 규칙(`app/files/access.py`).
- 서버는 프로세스 하나(uvicorn 워커 1개). 원본의 감사 기록(`audit()`)·검색 클릭 기록(`noteSearchClick`)은 옮기지 않는다.
- 비밀번호·토큰 값은 계획·코드·로그 어디에도 적지 않는다.
- 임시 파일(pytest 캐시, 로그, 빌드 결과, 스크린샷)은 커밋하지 않는다. `git add`는 경로를 하나씩.
- 테스트 도우미: `tests/members_fixtures.py`(`call`, `as_user`, `add_now`, `mws`), `tests/db_fixtures.py`(`create_database`, `set_fields`, `add_permissions`, `private_page`, `text`), `tests/test_apply_changes.py`(`op`, `tx`, `apply`), `tests/share_fixtures.py`(`sws`, `perm`). 이번 계획은 `tests/history_fixtures.py`(Task 1)를 더한다. 시각은 `app.history.record.now_ms`를 바꿔 끼워 정한다.

## Review Focus

- **기록이 권한을 새게 하지 않는가**: 지금 읽을 수 없는 하위 페이지·옮겨 간 블록·행·속성 값이 미리보기·업데이트·복원 계획(행 수)으로 보이면 안 되고, 편집 권한 없는 사람이 버전 목록·미리보기·이름 붙이기를 할 수 없어야 한다 → Task 2 `test_preview_hides_unreadable`, `test_preview_redacts_row_values`, `test_version_access_rules`, Task 3 `test_updates_respect_access`.
- **복원으로 우회하지 않는가**: 복원이 잠긴 데이터베이스·속성 규칙·공유·위치를 바꾸거나, 읽을 수 없는 파일 참조를 만들거나, 지금 읽을 수 없는 블록을 끌어오면 안 된다 → Task 2 `test_restore_keeps_sharing_and_location`, `test_restore_row_keeps_restricted_values`, `test_restore_refuses_unreadable_file`, `test_restore_skips_unreadable_block`.
- **휴지통 노출**: 목록에 편집 권한 없는 페이지, 다른 워크스페이스 페이지, 읽을 수 없는 조상 제목이 실리면 안 되고, 영구 삭제가 남의 페이지·살아 있는 페이지·`content`에만 적힌 남의 블록을 지우면 안 된다 → Task 4 `test_trash_lists_only_editable`, `test_trash_path_hides_unreadable_titles`, `test_delete_permanently_rules`, `test_delete_follows_real_children_only`.
- **지운 뒤 남는 것**: 영구 삭제 뒤 같은 ID로 레코드를 다시 만들어도 옛 파일 참조로 파일을 받을 수 없어야 한다 → Task 4 `test_delete_removes_file_refs`.
- **느려지지 않는가**: 큰 페이지(블록 5,000개 넘음)·한 호출에 많은 페이지·많은 버전에서 쓰기 경로가 블록마다 질의하거나 버전을 무한히 쌓지 않아야 한다 → Task 1 `test_snapshot_caps`, Task 5 `test_retention_rules`.

---

### Task 1: 기록 저장소와 저장 경로에서 쌓기

**Files:**
- Create: `backend/alembic/versions/0013_page_history.py`
- Create: `backend/app/history/__init__.py`, `store.py`, `serialize.py`, `record.py`
- Modify: `backend/app/records/apply.py` (저장 직전에 `note_history`, 모듈 docstring의 "옮기지 않은 것: 스냅샷·활동 기록" 지움)
- Create: `backend/tests/history_fixtures.py`
- Test: `backend/tests/test_history_record.py`

**Interfaces:**
- `store.py`: 표 `page_snapshots(id PK, page_id, space_id, created_time, author_ids JSONB, data JSONB)` 색인 `(page_id, created_time)`; `page_activity(id PK, space_id, page_id, block_id, user_id, type, created_time, last_time, data JSONB)` 색인 `(page_id, created_time)`·`(page_id, user_id, last_time)`; `snapshot_bookmarks(snapshot_id, user_id PK, name, created_time)`; `page_views(id PK, page_id, space_id, user_id, time)` 색인 `(page_id, time)`. 도우미 `latest_snapshot(db, page_id)`, `insert_snapshot(...)`, `authors_since(db, page_id, since)`(편집 활동만)
- `serialize.py`(원본 `history.ts`): `serialize_page(lookup, page_id) -> dict | None`(블록 5,000개 넘으면 None), `content_key(data) -> str`, `history_page_of(lookup, table, rec) -> str | None`, `snapshot_blocks(page_id, blocks) -> list[dict]`
- `record.py`: `async def note_history(db, lookup, user_id, changed: dict[str, Change], stored: dict[str, dict | None], now: int) -> None` — Task 설명대로. `snapshot_if_changed(db, page_id, authors, now) -> bool`

- [ ] **Step 1: 실패하는 테스트 작성** — `test_history_record.py`(`hws` 픽스처: `mws`, u1 개인 페이지 P에 문단 하나):
  - `test_edit_records_activity`: 편집 → `page_activity`에 (P, u1, `edited`) 한 줄, 2분 안 두 번째 편집은 같은 줄(`last_time` 갱신, blocks 합침), 6분 뒤는 새 줄. 새 페이지 만들기는 `created`
  - `test_first_edit_takes_base_snapshot`: 처음 편집 → 편집 전 상태 버전 하나(제목·문단이 옛 값)
  - `test_snapshot_after_pause`: 편집(t=0) → 30초 뒤 편집(버전 없음) → 2분 뒤 편집 → 버전 시각이 30초 편집 시각, 내용이 그때 상태, 작성자 u1
  - `test_snapshot_every_10_minutes_while_editing`: 30초 간격으로 11분 편집 → 10분 지난 첫 쓰기에서 버전
  - `test_row_edit_counts_for_database_page`: 페이지 안 데이터베이스 행 편집 → 그 페이지 활동, 행 페이지 자체 활동
  - `test_permission_change_recorded`: P에 u2 `reader` 추가 → 활동 `permissions`(`changes == [{"type": "user_permission", "userId": u2, "before": "none", "after": "reader"}]`), `edited` 줄 없음. 상속 끊기 → `unlinked: True`
  - `test_rejected_call_records_nothing`: 거절된 쓰기(403) → 활동·버전 없음
  - `test_snapshot_caps`: 블록 5,001개 페이지는 버전 없음, 활동은 있음
- [ ] **Step 2: 실패 확인** — `... pytest ... tests/test_history_record.py` → FAIL
- [ ] **Step 3: 구현**
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 관련 기존 테스트(`test_apply_changes.py`, `test_migrations.py`) PASS
- [ ] **Step 5: 커밋** — `feat: 페이지 버전·활동 기록을 저장 경로에서 쌓기`

### Task 2: 버전 기록 RPC(`getVersionHistory`, `getVersionPreview`, `bookmarkVersion`, `restoreVersion`)

**Files:**
- Create: `backend/app/history/access.py`(원본 `versionAccess.ts`), `backend/app/history/versions.py`(원본 `pages.ts` 버전 부분)
- Modify: `backend/app/main.py` (`import app.history.versions`)
- Test: `backend/tests/test_version_history.py`, `backend/tests/test_version_restore.py`

**Interfaces (원본 키 그대로):**
- `getVersionHistory {pageId, limit}` → `{"versions": [{"id", "createdTime", "authorIds", "current"}], "bookmarks": {id: name}, "recordMap"}`. 페이지 역할 `none` → 404, `read_and_write` 미만 → 403 `버전 기록은 편집 권한이 있는 사람만 볼 수 있습니다.` 버전이 없으면 지금 상태를 하나, 있으면 마지막 버전 뒤 편집을 접어 하나(바뀐 경우만). 최대 500개
- `getVersionPreview {snapshotId}` → `{"id", "pageId", "createdTime", "authorIds", "blocks", "changedBlockIds", "databases", "recordMap"}`(`databases`는 복원 계획 `[{blockId, name, status, reason?, owned, rows, inline}]`, 행 값은 보내지 않음)
- `bookmarkVersion {snapshotId, name}` → `{}`(`name`이 null/false면 지움, 200자)
- `restoreVersion {snapshotId, restoreDatabases}` → `{"recordMap", "databasesUnchanged"}`. 휴지통의 페이지 → 400 `휴지통에서 페이지를 먼저 복원하세요.`, 전체 페이지 데이터베이스 버전인데 전체 권한 없음 → 403 `이 데이터베이스를 복원하려면 전체 권한이 필요합니다.`

- [ ] **Step 1: 실패하는 테스트** — `test_version_history.py`: `test_history_lists_versions`(목록·current·작성자 레코드), `test_version_access_rules`(u2 읽기만 → 403, u3 공유 없음 → 404, 비로그인 401, 다른 페이지 버전 ID → 404), `test_bookmarks_are_per_user`, `test_preview_hides_unreadable`(하위 페이지를 u2와 끊어 숨김, 옮겨 간 블록), `test_preview_redacts_row_values`(행 페이지 버전의 제한 속성 값), `test_preview_changed_blocks`, `test_preview_database_plan_counts_only_readable_rows`. `test_version_restore.py`: `test_restore_brings_back_content`(제목·문단·지운 블록·추가된 블록은 지워짐·하위 페이지는 휴지통으로), `test_restore_keeps_sharing_and_location`, `test_restore_requires_edit`, `test_restore_trashed_page_400`, `test_restore_row_keeps_restricted_values`, `test_restore_refuses_unreadable_file`, `test_restore_skips_unreadable_block`, `test_restore_database_rows_and_locked`, `test_restore_takes_before_and_after_versions`
- [ ] **Step 2~4** — 실패 확인 → 구현 → 통과
- [ ] **Step 5: 커밋** — `feat: 버전 기록 보기·이름 붙이기·복원`

### Task 3: 업데이트·분석(`getPageUpdates`, `getPageStats`, `recordPageView`)과 공유 변경 표시

**Files:**
- Create: `backend/app/history/updates.py`
- Modify: `backend/app/records/handlers.py` (`recordPageView` 자리표시 지움), `backend/app/main.py`
- Modify: `frontend/apps/web/src/features/page/RightPanel.tsx`, Create: `frontend/apps/web/src/features/page/permissionChanges.ts`(+ `.test.ts`)
- Test: `backend/tests/test_page_updates.py`

**Interfaces:**
- `getPageUpdates {pageId, limit}` → `{"items", "createdTime", "createdBy", "recordMap"}`. 항목: 편집(`created`/`edited`, 최근 30개는 `props`·`changes`·`moreChanges`·`snapshotId`, 그 밖은 `blocks`), 댓글(`commented`/`replied`), **공유 변경**(`permissions`, `permissionChanges`, `unlinked`)
- `getPageStats {pageId, days}` → 원본 키 그대로(`days`, `totalViews`, `uniqueViews`, `viewers`, `editors`, `createdBy`, `createdTime`, `showViewHistory`, `analyticsDisabled`, `recordMap`)
- `recordPageView {pageId}` → `{"recorded": bool}`

- [ ] **Step 1: 실패하는 테스트** — `test_updates_lists_edits_with_diff`, `test_updates_include_comments_and_permissions`, `test_updates_respect_access`(읽을 수 없는 하위 페이지·행 블록 미리보기 빠짐, 읽기만 있는 사람 가능, 공유 없는 사람 404), `test_page_view_recorded_once_per_30_minutes`, `test_page_stats`(조회·편집자·조회 기록 숨김 설정), `test_analytics_disabled`
- [ ] **Step 2~4** — 실패 확인 → 구현 → 통과, 화면 테스트·typecheck
- [ ] **Step 5: 커밋** — `feat: 페이지 업데이트·분석과 공유 변경 기록 표시`

### Task 4: 휴지통(`getTrashFiltered`, `deleteBlocksPermanently`)

**Files:**
- Create: `backend/app/history/trash.py`
- Modify: `backend/app/main.py`
- Test: `backend/tests/test_trash.py`

**Interfaces:**
- `getTrashFiltered {spaceId, query, editedBy, ancestorId, teamIds, limit}` → `{"pages": [{"id", "path": [{"id", "table", "title"}], "deletedTime", "canDelete"}], "recordMap"}`
- `deleteBlocksPermanently {blockIds}` → `{}`

- [ ] **Step 1: 실패하는 테스트** — `test_trash_lists_top_deleted_pages`, `test_trash_filters`(검색·편집자·조상·팀), `test_trash_lists_only_editable`, `test_trash_path_hides_unreadable_titles`, `test_delete_permanently_rules`(편집 권한+만든 사람만, 살아 있는 페이지·문단은 건너뜀), `test_delete_removes_everything`(하위 블록·데이터베이스·행·보기·댓글·검색 색인·백링크·기록 표), `test_delete_removes_file_refs`, `test_delete_follows_real_children_only`
- [ ] **Step 2~4** — 실패 확인 → 구현 → 통과
- [ ] **Step 5: 커밋** — `feat: 휴지통 목록과 영구 삭제`

### Task 5: 기록 정리(예약 작업 `history-retention`)

**Files:**
- Create: `backend/app/history/retention.py`
- Modify: `backend/app/history/record.py`(처음 쓸 때 매일 작업을 예약)
- Test: `backend/tests/test_history_retention.py`

- [ ] **Step 1: 실패하는 테스트** — `test_retention_rules`(7일·90일 규칙, 최근 버전·이름 붙인 버전 남김, 페이지당 1,000개), `test_activity_and_views_pruned`, `test_job_reschedules_itself`
- [ ] **Step 2~4** — 실패 확인 → 구현 → 통과, 전체 백엔드 테스트
- [ ] **Step 5: 커밋** — `feat: 오래된 페이지 기록 정리`

---

## 사용자 확인 (구현 전에 답이 필요한 것 — 병렬 작업이라 [제안] 값으로 진행함)

- **기록 보관 기간**: 버전은 7일까지 모두, 90일까지 하루 하나, 그 뒤는 최근 버전·이름 붙인 버전만. 활동(누가·언제)·조회 기록은 365일. 더 길게(예: 버전 1년) 둘지 — 데이터베이스가 큰 페이지는 버전 하나가 수백 KB라 디스크와 함께 정한다. → **2026-12-02 밤 사용자 결정: 버전 100일**(하루 하나 규칙은 7일~100일, 활동·조회 365일 그대로). `2026-12-02-trash-retention.md` Task 1.
- **휴지통 자동 비우기**: 원본처럼 30일 지난 휴지통 페이지를 서버가 저절로 영구 삭제할지([제안] 지금은 하지 않음, 하게 되면 영구 삭제 전 사본을 30일 남기는 `retained_pages`도 함께). → **2026-12-02 밤 사용자 결정: 만든다.** 예약 작업 `trash-retention`(`2026-12-02-trash-retention.md`). `retained_pages`는 꺼낼 화면(엔터프라이즈 소유자 전용 관리자 콘텐츠 검색)이 없어 만들지 않았다.
- **퇴사자 개인 페이지 넘기기**(`getRecentlyLeft`·`transferPrivatePages`): 원본은 엔터프라이즈 전용. 사내에서 필요하면 계정 삭제(계정·관리자 계획)와 함께 만든다.

## 다른 계획으로 넘긴 것

- **계정·관리자:** 퇴사자 개인 페이지 넘기기, 관리자 콘텐츠 검색의 영구 삭제·보관 페이지 복원(`retained_pages`), 워크스페이스 삭제 때 기록 표 정리.
- **가져오기·내보내기:** 내보낸 파일 만료 정리와 함께 기록 표 크기 점검.
- **남은 일(고치지 않음):** `ServerWrite`로 바뀐 공유(게스트 빼기, 멤버 정리)는 페이지 기록에 남지 않음. 영구 삭제는 다른 접속자에게 방송하지 않음(원본과 같음, 열린 화면은 다음 새로고침까지 옛 내용). 휴지통 배너의 "N일 뒤 영구 삭제"는 자동 비우기 전까지 지켜지지 않음.
- **하지 않음:** 감사 기록(`audit`), 검색 클릭 기록(`noteSearchClick`), 공개 페이지 조회(`public`), 회의록 스냅샷 정리(회의록 없음).
