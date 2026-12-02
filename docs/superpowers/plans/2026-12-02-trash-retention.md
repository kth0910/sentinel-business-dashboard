# 버전 보관 100일·휴지통 자동 비우기 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

> **메모(2026-12-02 밤):** 2차 병렬 에이전트 `trash-retention`이 워크트리에서 만든 계획이다. main `b469939`에서 갈라졌다. 마이그레이션 없음(새 표를 만들지 않는다).

**Goal:** 사용자가 2026-12-02 밤에 정한 두 가지를 넣는다. (1) 페이지 버전 기록을 100일 보관한다(지금 90일). (2) 휴지통에 들어간 지 30일이 지난 페이지를 서버가 매일 한 번 영구 삭제한다. 그러면 휴지통 아래 "이 페이지는 휴지통에서 30일 후 자동으로 삭제됩니다" 문구와 휴지통 페이지 배너의 "N일 뒤 영구 삭제"가 사실이 된다.

**Architecture:** (1) `app/history/retention.py`의 `DELETE_AFTER_DAYS`만 100으로 바꾼다(이름 붙인 버전·가장 최근 버전을 남기는 규칙, 활동·조회 365일은 그대로). (2) 새 모듈 `app/history/trash_retention.py`: 예약 작업 `trash-retention`(키도 같음)이 매일 한국 시간 03:00에 돈다. 레코드 쓰기 잠금(`WRITE_LOCK_KEY`)을 잡은 짧은 트랜잭션마다 휴지통 맨 위 페이지 몇 개를 골라 `app.history.trash`의 `_subtree`·`purge`(사람이 누르는 영구 삭제와 같은 경로)로 지우고 커밋한다. 처음 예약은 `history-retention`과 같은 자리(`app.history.record.note_history`의 첫 기록)에서 만들고, 작업이 돌 때마다 다음 날 것을 다시 넣는다. (3) "휴지통에 들어간 시각"은 블록의 `deleted_time`이다. 지금은 화면이 보낸 값을 그대로 저장하므로 `app/records/apply.py`가 페이지가 휴지통에 들어가는 순간(살아 있음 → `alive: false`) 서버 시각으로 덮어쓰고, 이미 휴지통에 있는 페이지의 `deleted_time`은 바꾸지 못하게 한다.

**Tech Stack:** Python 3.15, FastAPI, SQLAlchemy 2.0 async + psycopg 3, PostgreSQL 17, pytest.

## 결정 [제안]

- **휴지통 기간은 30일 고정.** 원본은 엔터프라이즈 워크스페이스만 `space.settings.trash_retention_days`로 바꿀 수 있고 나머지는 30일(`@nc/shared/retention.ts`). 이 저장소의 워크스페이스는 모두 `plus`라 화면도 30일을 보여 주므로 서버도 30일 고정으로 한다(설정 값은 읽지 않음).
- **휴지통에 들어간 시각 = `deleted_time`, 서버가 찍는다(원본과 다름).** 원본은 화면이 보낸 `deleted_time`을 믿는다. 그대로 두면 편집 권한만 있는 사람(만든 사람이 아니라 영구 삭제는 못 함)이 `deleted_time: 0`으로 휴지통에 넣어 다음 날 새벽 영구 삭제되게 할 수 있고, 시계가 틀린 PC도 기간을 틀리게 만든다. 그래서 `applyChanges` 저장 직전에 페이지(`page`, `collection_view_page`)가 휴지통에 들어가면(이전 값이 `alive: false`가 아님) `deleted_time`을 서버 시각으로 덮어쓰고, 이미 휴지통에 있던 페이지는 이전 `deleted_time`을 그대로 둔다(없었으면 없는 채로). 복원(`alive: true`)할 때 화면이 `deleted_time`을 지우는 것은 그대로 둔다.
- **옛 항목은 자동 비우기 시작일부터 센다.** 원본은 `deleted_time`(없으면 `last_edited_time`)을 그대로 쓰지만, 그러면 이 기능이 처음 돌 때 오래전에 휴지통에 들어간 옛 항목(화면이 보낸 `deleted_time`이 있거나 없음)이 예고 없이 한꺼번에 지워진다. 그래서 휴지통에 들어간 시각을 `max(숫자 deleted_time 또는 last_edited_time, 2026-12-03 00:00 KST)`로 본다(구현 중 검토로 숫자 값에도 바닥을 둠). 옛 항목은 빨라도 2027-01-02 새벽에 지워진다(그동안 배너의 남은 날 수는 옛 값 기준이라 실제보다 짧게 보일 수 있음). 서버가 찍는 새 값은 늘 이 날보다 뒤라 영향이 없다. 배포가 많이 늦어지면 `trash_retention.LEGACY_FROM`을 배포일로 옮긴다.
- **자동 비우기 대상 = 휴지통 목록에 보이는 맨 위 페이지(원본과 같음).** 블록 종류가 페이지이고 `alive: false`이며, 부모가 휴지통에 든 블록이면 건너뛴다(부모와 함께 지워진다). 데이터베이스 행 페이지(부모가 데이터 소스)도 따로 휴지통에 들어간 것이면 대상이다. 지우는 범위·곁 표 정리(검색 색인·백링크, `file_refs`, 자동화와 실행 기록, 방문 기록 `page_visit`, 알림 받기 `follow`, 버전·활동·조회 기록)는 사람이 누르는 영구 삭제(`deleteBlocksPermanently`)와 같은 `purge`를 쓴다. 권한 검사는 하지 않는다(서버 작업).
- **한 번에 지우는 양에 상한, 잠금은 짧게.** 후보 고르기(블록 전체를 훑는 질의)와 너무 큰 페이지 걸러내기는 잠금 없이 하고, 쓰기 잠금 안에서는 후보가 아직 대상인지(휴지통에 있음, 30일 지남, 부모가 휴지통에 들지 않음) 다시 본 뒤 지운다. 한 트랜잭션에는 페이지 20개 또는 레코드 5,000개까지만 지우고 커밋한다(페이지 하나가 5,000개를 넘으면 그 페이지 하나만). 한 번 실행에서 이런 묶음을 25번까지 돌고, 더 남으면 다음 날이 아니라 1분 뒤에 이어서 하도록 예약한다(예약 실행기가 다른 작업을 오래 기다리게 하지 않게). 하위 트리가 50,000개를 넘는 페이지(`MAX_SUBTREE`)와 지우다 오류가 난 페이지는 로그만 남기고 건너뛰며(페이지마다 SAVEPOINT라 나머지는 지워짐), 이어지는 실행에 건너뛸 목록(최대 1,000개)을 넘겨 1분마다 같은 페이지를 다시 붙잡지 않는다. 다음 날 실행에서 다시 본다.
- **`retained_pages`는 만들지 않는다(원본과 다름).** 원본은 휴지통에서 영구 삭제된 페이지(사람이 누른 것과 자동 비우기 모두)의 사본을 `retained_pages`에 30일 더 두고, **엔터프라이즈 워크스페이스 소유자만** 관리자 콘텐츠 검색 › "Retained pages"에서 찾아 복원한다(`adminRestoreRetained`). 이 저장소에는 엔터프라이즈가 없고 관리자 콘텐츠 검색의 보관 페이지 복원도 없으므로, 사본을 남겨도 아무도 꺼낼 수 없는 데이터가 디스크에만 쌓인다. 휴지통에서 30일 동안 누구나(편집 권한) 복원할 수 있다.
- **작업 시각은 한국 시간 03:00.** 기록 정리(`history-retention`, 04:00)보다 먼저 돌아, 지운 페이지의 기록은 `purge`가 지우고 남은 고아도 04:00 정리가 잡는다.

## Global Constraints

`2026-12-01-sharing.md`·`2026-12-02-history-trash.md`의 Global Constraints를 그대로 따른다. 특히: 새 Python 패키지 없음, 테스트는 `uv run --directory backend python -m pytest -q -p no:cacheprovider`(병렬 작업 중에는 자기 임시 PostgreSQL을 `TEST_DATABASE_URL`·`DATABASE_URL`로), 영구 삭제는 레코드 쓰기 잠금을 잡은 한 트랜잭션, 서버 기록·오류 문구는 한국어, 비밀 값은 어디에도 적지 않음.

## Review Focus

- **지우면 안 되는 것을 지우지 않는가**: 복원된 페이지, 29일 된 휴지통 페이지, 휴지통 페이지의 `content`에만 적힌 남의 블록, 다른 워크스페이스 → `test_auto_empty_rules`, `test_auto_empty_follows_real_children_only`.
- **`deleted_time`을 사람이 당기지 못하는가**: 휴지통에 넣을 때 보낸 옛 시각, 휴지통에 든 페이지의 `deleted_time` 고치기 → `test_trash_time_is_server_time`.
- **지운 뒤 남는 것**: `file_refs`·`page_visit`·`follow`·자동화·기록 표 → `test_auto_empty_cleans_side_tables`.
- **DB를 오래 잡지 않는가**: 후보 고르기는 잠금 밖, 묶음 상한과 이어서 하기, 실패·너무 큰 페이지 건너뛰기 → `test_auto_empty_batches_and_continues`, `test_auto_empty_skips_too_big`, `test_auto_empty_skips_failing_page`.

---

### Task 1: 버전 기록 보관 100일

**Files:** Modify `backend/app/history/retention.py`, Test `backend/tests/test_history_retention.py`

- [x] `test_retention_rules`에 95일(하루 하나 남김)·101일(지움) 버전을 더해 실패 확인 → `DELETE_AFTER_DAYS = 100` → 통과
- [x] 화면 문구 확인: `frontend/apps/web/src`에 버전 보관 기간(90일)을 적은 곳은 없다(90일 문구는 분석·검증 기간 선택지로 버전 기록과 무관).

### Task 2: 휴지통에 들어간 시각을 서버가 찍기

**Files:** Modify `backend/app/records/apply.py`, Test `backend/tests/test_trash_retention.py`

- [x] `test_trash_time_is_server_time`: 화면이 옛 `deleted_time`을 보내도 서버 시각으로 저장, 휴지통에 든 페이지의 `deleted_time`을 고쳐도 그대로, 다시 휴지통에 넣으면 새로 셈, 페이지가 아닌 블록은 손대지 않음, 휴지통에 든 블록을 페이지로 바꾸면 그때 찍음.

### Task 3: 휴지통 자동 비우기 예약 작업

**Files:** Create `backend/app/history/trash_retention.py`, Modify `backend/app/history/record.py`(처음 예약), `backend/app/main.py`(처리기 등록 import), Test `backend/tests/test_trash_retention.py`

- [x] `test_auto_empty_rules`(30일 지난 것 지움, 29일 남김, 복원된 것 남김, 부모와 함께 든 하위 페이지는 부모와 함께, 따로 든 데이터베이스 행, 옛 항목 유예), `test_trash_then_auto_empty_end_to_end`, `test_auto_empty_cleans_side_tables`, `test_auto_empty_follows_real_children_only`, `test_auto_empty_batches_and_continues`, `test_auto_empty_skips_too_big`, `test_auto_empty_skips_failing_page`, `test_next_run`, `test_job_scheduled_and_reschedules`

## 사용자 확인

- **설정 › 보안 › 데이터 보존의 "삭제된 페이지 보관 기간" 줄**: 원본 문구는 "휴지통에서 나간 페이지를 소유자가 일정 기간 복원할 수 있다"인데 `retained_pages`를 만들지 않았으므로 사실이 아니다(엔터프라이즈 전용이라 드롭다운은 잠겨 있음). 이 줄을 숨길지 정해야 한다(설정 화면은 번역 에이전트 범위라 이번에 고치지 않음).
- **휴지통 기간 30일을 바꿀지**: 바꾸려면 `trash_retention.TRASH_DAYS`와 화면 `@nc/shared/retention.ts`의 `DEFAULT_RETENTION_DAYS`를 함께 바꾼다.

## 다른 계획으로 넘긴 것

- 휴지통에 든 페이지가 휴지통에 든 **페이지가 아닌** 블록(토글 등) 안에 있으면, 휴지통 목록에도 안 보이고 자동 비우기도 건너뛴다(부모가 휴지통에 든 것으로 봄, 원본·휴지통 목록과 같은 규칙). 그 데이터는 계속 남는다. 고치려면 휴지통 목록과 함께 "가장 가까운 페이지 조상" 기준으로 바꾼다.
- 후보 질의는 `records`의 `alive`·`data->>'type'`에 색인이 없어 블록 전체를 훑는다(잠금 밖, 하루 한 번). 블록이 아주 많아지면 부분 색인(`WHERE tbl='block' AND alive IS FALSE`) 마이그레이션을 더한다.

- 하위 트리가 50,000개를 넘는 휴지통 페이지는 자동으로도, 손으로도 영구 삭제되지 않는다(로그만). 나눠 지우기는 필요해지면 만든다.
- 자동 비우기는 다른 접속자에게 방송하지 않는다(사람이 누르는 영구 삭제와 같음).
