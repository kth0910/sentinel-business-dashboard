# 데이터베이스 서버 후속 수정 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 데이터베이스 서버 계획(`2026-11-30-database-server.md`) 최종 검토에서 남긴 지적 I1(블록 type 바꾸기로 권한 상승), I2(큰 쓰기·방송 성능), M3~M6(경미 지적)과 복사본 `created_time`을 고친다.

**Architecture:** 기존 구조를 유지하고 해당 지점만 고친다. 권한 검사는 `app/databases/dbaccess.py`(guard 훅), 방송은 `app/realtime/hub.py`·`app/realtime/access.py`, 서버 쓰기 RPC는 `app/databases/*.py`.

**Tech Stack:** Python 3.15, FastAPI, SQLAlchemy 2.0 async + psycopg 3, PostgreSQL 17(JSONB), pytest. 화면 코드는 고치지 않는다.

**Spec:** `docs/superpowers/specs/2026-11-25-daily-report-dashboard-design.md` (0·0.1·0.2장). 지적 원문은 `docs/agent_dev_log/2026-12-01.md` 세션 1 "문제와 해결"·"남은 일".

**참고 원본(읽기만, 실행·설치 금지):** `C:\Users\sentinel\Desktop\기획\litpage-ref` (litpage f55fead). 서버 `apps/server/src`, 공유 `packages/shared/src`.

## 이번 계획의 결정 [제안]

- **I1은 블록 `type`이 아니라 "이 블록을 부모로 둔 데이터 소스가 있는가"로 판단한다.** 블록 이동 검사(`database_block_move_problem`)는 타입과 상관없이 모든 블록 이동에 적용하고, 규칙·제한 속성이 있는 데이터 소스를 호스트하는 블록의 `type` 변경도 전체 권한(editor)만 허용한다. 블록 이동마다 `collection` 자식 조회가 한 번 늘지만 색인된 조회 하나다.
- **I2 방송은 요청 경로에서 뗀다.** 커밋 뒤 훅은 방송할 변경을 허브의 방송 대기열에 넣고 바로 돌아온다. 허브의 방송 전담 태스크 하나가 대기열을 순서대로 처리하므로 커밋 순서가 유지된다. 클라이언트마다 DB 세션 하나와 `Lookup` 하나로 그 방송의 모든 레코드 역할·가리기를 계산한다(레코드마다 세션을 열지 않는다). `hub.drain()`은 방송 대기열까지 비운 뒤 돌아온다(테스트가 기다리는 지점).
- **I2 복사 예산:** 원본 `hit()`처럼 사용자별 1시간 창에서 복제·CSV 가져오기·템플릿 적용으로 만드는 블록 수를 50,000개로 제한한다(메모리, 워커 하나 기준). 넘으면 429가 아니라 기존 오류 클래스 중 413 `PayloadTooLargeError("잠시 뒤에 다시 시도해 주세요. 한 시간에 복사할 수 있는 양을 넘었습니다.")`. 서버를 다시 켜면 초기화된다.
- **M3은 통째 `set` 대신 좁은 연산으로 바꾼다.** 템플릿 적용·행 복제가 기존 레코드를 고칠 때 `properties` 전체 대신 속성마다 `set` 경로(`properties.<id>`), `content`·`page_sort`는 `listAfter`/`listBefore`를 쓴다. 쓰기 잠금 안에서 적용되므로 그 사이 다른 사람이 바꾼 다른 값은 덮지 않는다.
- **M4: 레코드 맵에 따라가는 사람·관계 대상은 가린 뒤의 행 값에서 고른다.** `getMyTasks`는 사용자가 값을 볼 수 없는 사람 속성으로 행을 고르지 않는다(원본보다 엄격).
- **M5: 상수를 한 곳에 둔다.** `DATABASE_BLOCK_TYPES`, `MAX_COPY_BLOCKS`, `UNTITLED`, `DEFAULT_TIME_ZONE`은 정의를 하나만 남기고 나머지는 import한다. `app.records` ↔ `app.databases` 사이 함수 안 import는 순환을 실제로 일으키지 않는 것은 모듈 맨 위로 올리고, 순환이 실제로 생기는 것만 남기되 이유 주석을 단다.
- **M6: 권한을 잃은 접속자는 그 페이지에서 뺀다.** 방송 중 권한에 영향을 줄 수 있는 변경(블록의 `permissions`·`parent_id`·`parent_table`·`alive`, collection의 `permission_rules`, space·team 레코드)이 있으면 페이지를 연 클라이언트마다 접근을 다시 확인하고, 잃었으면 `client.page`·`presence`를 비우고 그 페이지 접속자 목록을 다시 보낸다.
- **복사본 `created_time`:** 복사한 행의 만든 시각을 `now - (개수 - 1 - 순번)`으로 줘서 마지막 복사본이 `now`이고 미래 시각이 생기지 않게 한다(고유 ID 순서는 그대로 원본 순서).

## Global Constraints

- 화면에 새로 보이는 문구와 서버 오류 메시지는 모두 한국어. guard 내부 거절 사유(서버 기록에만 남음)는 기존처럼 영어여도 된다.
- Python 3.15 시스템 인터프리터, uv `python-preference = "only-system"`. **새 Python 패키지는 넣지 않는다.**
- 이 PC는 실행 파일 호출이 막힌다. 항상 `python -m` 형식:
  - 백엔드 테스트: `uv run --directory backend python -m pytest -q -p no:cacheprovider` (파일 하나만이면 뒤에 `tests/test_x.py`)
  - 테스트 DB는 하나뿐이다. **테스트를 두 곳에서 동시에 돌리지 않는다.**
- 레코드 쓰기 통로는 둘뿐이다. 사용자를 대신하는 쓰기는 `app.databases.common.apply_as_user`, 그 밖의 서버 쓰기는 `ServerWrite`. RPC 처리 함수에서 `put_record`·`seed.save`를 직접 부르지 않는다.
- 오류는 기존 클래스로: 401 `UnauthorizedError`, 400 `ValidationError`, 403 `PermissionDenied`, 404 `NotFoundError`, 413 `PayloadTooLargeError`.
- 기존 가리기 규칙을 깨지 않는다(다른 워크스페이스 사람의 `lit_user.email`, 일반 멤버의 `invite_link_code`·`member_requests`, 속성 권한 가리기).
- 서버는 프로세스 하나(uvicorn 워커 1개).
- 임시 파일은 커밋하지 않는다. 테스트는 `-p no:cacheprovider`. 구현 담당은 커밋하지 않고 변경만 남기며, 커밋은 진행자가 개발 로그와 함께 한다(사용자 일괄 승인 2026-12-01). 푸시는 따로 확인한다.
- 테스트 도우미: `backend/tests/members_fixtures.py`, `backend/tests/db_fixtures.py`, `backend/tests/test_apply_changes.py`의 `op`·`tx`·`apply`. `applyChanges`는 호출마다 새 트랜잭션 ID.

## Review Focus

- I1: 편집 권한(read_and_write)만 있는 사람이 type 바꾸기·이동·되돌리기를 한 호출로든 여러 호출로든 해서 규칙 있는 데이터베이스를 자기 페이지 아래로 옮기면 안 된다.
- I2: 방송 순서가 커밋 순서와 같아야 하고, 레코드별 가리기 결과가 지금과 같아야 한다(속성 권한·이메일·초대 코드).
- M3: 서버 쓰기 RPC가 다른 사람의 동시 편집을 덮지 않는다.

---

### Task 1: I1 — 블록 type 바꾸기 우회 막기

**Files:** Modify `backend/app/databases/dbaccess.py`. Test `backend/tests/test_database_schema_rules.py`(기존 이동 테스트 옆에 추가).

- `database_update_decision`에서 블록 이동이면(`parent_id`·`parent_table`이 바뀜) `before`의 `type`과 상관없이 `database_block_move_problem`을 부른다.
- 블록의 `type`이 바뀌는 수정에서 그 블록이 `_hosted_collections` 중 규칙(`permission_rules` 비어 있지 않음)이나 제한 속성(삭제된 속성 포함)이 있는 데이터 소스를 호스트하면 전체 권한(editor)만 허용한다. 문구는 `FULL_ACCESS_MOVE_MESSAGE`를 재사용하거나 같은 형식의 새 영어 사유.
- 테스트(고치기 전 코드에서 먼저 실패 확인):
  - `test_type_swap_move_in_one_call_refused`: read_and_write 사용자가 한 `applyChanges`에서 규칙 있는 데이터베이스 블록 `type`→`page`, `parent_id`를 자기 페이지로, `type`을 되돌리기 → 403, 아무것도 저장되지 않음
  - `test_type_swap_move_across_calls_refused`: 같은 것을 세 번의 호출로 → 첫 호출(type 변경)부터 403
  - `test_type_change_without_rules_allowed`: 규칙·제한 속성 없는 데이터베이스 블록의 type 변경은 read_and_write도 200(지금 동작 유지)
  - `test_editor_can_move_guarded_block`: editor는 type 변경·이동 200

### Task 2: I2(1) — 방송을 요청 경로에서 떼고 클라이언트마다 세션 하나로

**Files:** Modify `backend/app/realtime/hub.py`, `backend/app/realtime/access.py`, 필요하면 `backend/app/main.py`. Test `backend/tests/test_realtime_hub.py`(가짜 Access를 쓰는 기존 테스트 유지·보완), `backend/tests/test_realtime_ws.py`.

- `Access` 프로토콜에 묶음 메서드 `async def records(self, changes: list[Change], user_id: str) -> list[dict]`(보낼 `{"table","id","version","value","role"}` 목록, 역할 `none`은 뺌)를 더한다. `DbAccess.records`는 `SessionLocal()` 하나, `Lookup` 하나로 모든 변경의 `record_role`과 가리기(`redact_space`, `redact_database_record`, `UserVisibility.user`)를 계산한다. 기존 단건 메서드(`role`, `view`)는 다른 곳에서 쓰지 않으면 지운다(테스트 가짜 포함 정리).
- 허브의 구독·소유자 판단(`ch.space_id not in c.spaces` 분기)은 지금 규칙 그대로 허브에 남기고, 그 분기를 통과한 변경만 `records`에 넘긴다.
- `broadcast(changes, origin)`는 방송 대기열에 넣고 바로 돌아온다. 허브가 방송 전담 태스크를 하나 두고(처음 필요할 때 만들고, 실패해도 다음 항목을 계속 처리하며 오류는 기록) 대기열 순서대로 처리한다. `drain()`은 방송 대기열이 빌 때까지 기다린 뒤 클라이언트 전송 큐도 비운다.
- 커밋 훅(`run_commit_hooks`)은 그대로 두되, 허브 방송이 즉시 돌아오므로 요청이 방송을 기다리지 않는다.
- 테스트:
  - `test_broadcast_returns_before_delivery`: 느린 가짜 Access(`records`가 `asyncio.sleep`)로 `broadcast` 호출이 바로 돌아오고, `drain()` 뒤에 받음
  - `test_broadcast_order_kept`: 연속 두 방송의 메시지 순서가 같음
  - `test_access_records_one_session`: `DbAccess.records`가 레코드 여러 개에 대해 `SessionLocal`을 한 번만 연다(monkeypatch로 횟수 셈)
  - 기존 실시간·속성 가리기·이메일 가리기 테스트가 그대로 통과

### Task 3: I2(2) — 사용자별 복사 예산, 하위 항목 묶음 읽기, 찾기 작업량 상한

**Files:** Create `backend/app/databases/budget.py`. Modify `backend/app/databases/rows.py`, `duplicate.py`, `templates.py`, `copy.py`(화면 복제 `nc_copy` 경로 포함), `dbaccess.py`(`subitem_problem`), `reads.py`, 필요하면 `backend/app/records/permissions.py`(`Lookup`에 묶음 읽기). Test `backend/tests/test_database_budget.py`, 기존 테스트 보완.

- `budget.py`: `COPY_BUDGET = 50_000`, `COPY_WINDOW_MS = 3_600_000`, `def spend_copy_budget(user_id: str, blocks: int) -> None` — 지난 1시간 동안 그 사용자가 쓴 양 + `blocks`가 예산을 넘으면 `PayloadTooLargeError("잠시 뒤에 다시 시도해 주세요. 한 시간에 복사할 수 있는 양을 넘었습니다.")`, 아니면 기록. 테스트용 `reset_copy_budget()`. 쓰기 전에 만들 블록 수를 알고 확인한다(거절이면 아무것도 저장하지 않음). 저장이 실패하면 쓴 양을 되돌리지 않아도 된다(원본 `hit()`와 같음).
- 적용 지점: `duplicateDatabaseRows`, `importCsvToCollection`, `duplicateBlock`, `duplicateDatabase`, `applyDatabaseTemplate`, `applyChanges`의 `nc_copy` 복사(`copy_marked_sources`, 사용자 ID로).
- `subitem_problem`의 `load_subtree`·`load_ancestors`가 블록을 하나씩 `g.get`하지 않도록, 한 단계의 ID들을 한 번에 읽는 묶음 읽기를 쓴다(호출 안에서 바뀐 레코드는 그 값이 우선).
- `resolveUniqueId`·`searchDataSources`: 한 요청에서 역할을 계산하는 후보 수에 상한을 둔다(`resolveUniqueId`는 이미 `MAX_UID_CANDIDATES = 2000`으로 후보를 자르면 역할 계산도 그 안에서만 하는지 확인, `searchDataSources`는 역할 계산 후보 `MAX_SEARCH_CANDIDATES = 2000`). 상한을 넘으면 그때까지 찾은 결과만 준다.
- 테스트:
  - `test_copy_budget_refuses_after_limit`: `COPY_BUDGET`을 monkeypatch로 작게(예: 10) 하고 행 복제를 반복 → 넘는 호출은 413이고 새 행이 생기지 않음, 다른 사용자는 영향 없음
  - `test_copy_budget_window`: 시간을 monkeypatch로 1시간 넘기면 다시 됨
  - `test_subitem_check_batches_reads`: 하위 항목 3단계 트리에서 부모 연결 시 블록 읽기 SQL 횟수가 단계 수에 비례(행 수에 비례하지 않음) — 횟수를 세는 방법은 구현 담당이 정한다
  - `test_search_candidates_capped`: 상한을 작게 monkeypatch하고 많은 데이터 소스를 만들면 결과가 상한 이하이고 오류 없음

### Task 4: M3 — 서버 쓰기가 동시 편집을 덮지 않게

**Files:** Modify `backend/app/databases/templates.py`, `backend/app/databases/rows.py`(그리고 같은 패턴이 있으면 `duplicate.py`). Test `backend/tests/test_database_templates.py`, `backend/tests/test_database_rows.py`.

- 기존 레코드를 고치는 연산에서 `properties`·`content`·`page_sort`(그리고 같은 방식으로 통째 `set`하는 다른 키)를 통째로 `set`하지 않는다. 속성은 `set` 경로 `["properties", <id>]`, 목록은 `listAfter`/`listBefore`(위치 기준 ID가 있으면 `after`/`before`), 지우기는 `listRemove`. 새로 만드는 레코드는 지금처럼 통째 `set`해도 된다.
- `content`·`page_sort`에 넣을 위치는 지금 결과와 같아야 한다(원본 행 바로 뒤 등).
- 테스트: 연산을 만든 뒤 적용 전에 다른 사용자가 같은 레코드의 다른 속성·다른 자식을 바꾼 상황을 재현한다(빌드 함수와 적용을 나눠 부르거나 monkeypatch로 적용 직전에 끼어든다). 그 변경이 결과에 남아야 한다.
  - `test_template_keeps_concurrent_property_edit`
  - `test_duplicate_rows_keeps_concurrent_page_sort_edit`

### Task 5: M4 — 숨긴 사람·관계 값이 레코드 맵과 내 작업으로 새지 않게

**Files:** Modify `backend/app/records/pages.py`(`_add_collection_records`), `backend/app/databases/reads.py`(`getMyTasks`, 그리고 같은 방식으로 사람·관계 대상을 더하는 `loadCollectionRows` 등이 있으면 같이). Test `backend/tests/test_property_access.py` 또는 `test_database_reads.py`.

- 레코드 맵에 넣을 사람(`lit_user`)과 관계 대상 블록은 그 사용자에게 가린 뒤의 행 값(`rm.add`가 실제로 넣는 값)에서 고른다. 숨긴 속성 값에만 나오는 사람·관계 대상은 넣지 않는다(다른 이유로 필요하면 그대로 들어감).
- `getMyTasks`는 사용자의 속성 역할로 값을 볼 수 없는(`can_see_property_values`가 거짓) 사람 속성을 담당자 판단에 쓰지 않는다.
- 테스트:
  - `test_hidden_person_value_user_not_in_record_map`: 숨긴 사람 속성에만 있는 사용자가 `loadPage` 레코드 맵 `lit_user`에 없음, 보이는 속성에 있는 사용자는 있음
  - `test_hidden_relation_target_not_in_record_map`
  - `test_my_tasks_ignores_hidden_assignee`

### Task 6: M5 + 복사본 created_time — 상수 하나로, import 정리

**Files:** Modify `backend/app/records/*.py`, `backend/app/databases/*.py` 중 해당 상수·import가 있는 파일, `backend/app/databases/copy.py`(created_time). Test `backend/tests/test_duplicate.py`.

- `DATABASE_BLOCK_TYPES`, `MAX_COPY_BLOCKS`, `UNTITLED`, `DEFAULT_TIME_ZONE`을 각각 한 곳에서만 정의한다(값이 같은지 먼저 확인하고, 다르면 진행자에게 보고).
- `app.records`와 `app.databases`가 서로를 함수 안에서 import하는 곳을 찾아, 모듈 맨 위로 올려도 순환 import가 생기지 않는 것은 올린다. 순환이 생기는 것은 남기고 `# 순환 import: <모듈> → <모듈>` 주석을 단다. 동작은 바꾸지 않는다.
- 복사본 행의 `created_time`을 `now - (개수 - 1 - 순번)`으로(미래 시각 없음, 원본 순서 유지). 테스트 `test_copied_rows_not_in_future`: 행 여러 개를 복제한 뒤 모든 복사본 `created_time <= 호출 끝난 뒤 now_ms()`, 고유 ID가 원본 순서대로.
- 전체 테스트가 그대로 통과하는 것이 이 작업의 주된 검증이다.

### Task 7: M6 — 권한을 잃은 접속자를 페이지에서 빼기

**Files:** Modify `backend/app/realtime/hub.py`. Test `backend/tests/test_realtime_hub.py`.

- 방송을 처리할 때(Task 2의 방송 전담 태스크 안에서), 변경 중에 권한에 영향을 줄 수 있는 것(블록의 `permissions`·`parent_id`·`parent_table`·`alive`가 바뀐 것은 판단할 수 없으므로 블록·collection·space·team 레코드가 있으면 모두로 본다)이 있으면, 페이지를 연 클라이언트마다 `access.page(c.page, c.user_id)`를 다시 확인한다. 같은 (사용자, 페이지)는 한 번만 확인한다.
- 접근을 잃었으면 `client.page = None`, `client.presence = None`으로 바꾸고 그 페이지의 접속자 목록을 남은 사람들에게 다시 보낸다. 접근을 잃은 클라이언트에게는 그 페이지 접속자 메시지를 더 보내지 않는다.
- 테스트(가짜 Access):
  - `test_viewer_removed_after_losing_access`: 두 클라이언트가 같은 페이지, 한 명의 접근을 끄고 블록 변경을 방송 → 남은 사람에게 접속자 목록이 그 사람 없이 다시 감, 빠진 사람은 이후 presence 방송을 받지 않음
  - `test_presence_not_rechecked_for_unrelated_tables`: `space_view`만 바뀐 방송은 `page` 확인을 부르지 않음
