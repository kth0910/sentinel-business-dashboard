# 데이터베이스 서버 기능 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 노션 데이터베이스(collection, collection_view, 행 = collection 아래 page 블록)가 서버와 함께 원본처럼 동작하게 한다. 행 단위 접근 규칙·"내용 편집"·"만들기 가능" 권한과 속성 권한을 서버가 읽기(가리기)와 쓰기(거절) 모두에서 지키고, 잠긴 데이터베이스·하위 항목·고유 ID를 원본 규칙대로 처리하고, 화면이 부르는 데이터베이스 RPC(관계 행 읽기, 데이터 소스 검색, 행 복제, CSV 가져오기, 고유 ID 찾기, 내 작업, 블록·데이터베이스 복제, 데이터베이스 템플릿 적용)를 만든다.

**Architecture:** 원본과 같이 **화면이 쿼리를 계산한다.** 필터·정렬·그룹·집계·수식·관계·롤업과 모든 보기(표·보드·목록·캘린더·갤러리·타임라인·차트·피드)는 화면이 받은 레코드로 `@nc/shared/database`의 `runQuery`와 수식 엔진을 돌려 그린다(`features/database/data.ts`). 데이터베이스 만들기, 행·속성·보기 추가와 수정, 연결된 데이터베이스, 관계의 양쪽 값 쓰기, 템플릿 페이지 만들기는 모두 화면이 `applyChanges`로 보낸다. 그래서 서버 일은 세 가지다. (1) 레코드를 권한대로 내보낸다: 행 단위 규칙·만들기 권한을 반영한 역할 계산, 속성 권한으로 값과 속성 가리기(레코드 맵·실시간 방송·RPC 응답 모두). (2) 쓰기 규칙을 검사한다: 원본 `dbaccess.ts`를 새 모듈로 옮겨 `guard.py` `TxGuard`에 끼운다. (3) 서버가 정하는 값과 서버에서 하는 편이 나은 일을 맡는다: 고유 ID 번호와 "만든 사람" 기본값(저장 직전 단계), 복제·템플릿 적용·CSV 가져오기(사용자 권한으로 `apply_transactions`에 넣는다), 관계 행 읽기·데이터 소스 검색. 새 코드는 새 패키지 `backend/app/databases/`에 둔다.

**Tech Stack:** Python 3.15, FastAPI, SQLAlchemy 2.0 async + psycopg 3, PostgreSQL 17(JSONB), Alembic, pytest. 화면은 기존 React 19 + Vite(가져온 litpage 코드, 이번 계획에서 고치지 않는다).

**Spec:** `docs/superpowers/specs/2026-11-25-daily-report-dashboard-design.md` (0장·0.1장·0.2장이 우선. 0.1 "AI를 빼고 litpage의 노션 기능은 모두 넣는다"와 0.2의 계획 순서 "데이터베이스 서버 기능"을 구현한다)

**범위:** 원본 순서의 두 번째 묶음 "데이터베이스 서버 기능". 원본 `api/modules/relations.ts`(`loadCollectionRows`), `database.ts`(`searchDataSources`, `importCsvToCollection`, `applyDatabaseTemplate`), `dbstruct.ts`(`duplicateDatabaseRows`, `getMyTasks`, `resolveUniqueId`), `api/handlers.ts`의 `duplicateBlock`, `move.ts`의 `duplicateDatabase`, 서버 모듈 `propaccess.ts`·`dbaccess.ts`·`rowdefaults.ts`·`dbcopy.ts`·`automations/templates.ts`, `records.ts`·`authz.ts`의 데이터베이스 관련 부분(`collectionRole`, `redactDatabaseRecord`, `propertyThreadVisible`, `canAddDatabaseRows`, `checkCreatedRecord`, 스키마 크기 제한), 공유 로직 `packages/shared/src/database/access.ts`·`propertyAccess.ts`·`subitems.ts` 일부와 `automation/templateVars.ts`를 다룬다. 자동화·양식·AI·템플릿 갤러리·CSV 병합은 맨 끝 "다른 계획으로 넘긴 것"에 있다. `searchFilters.ts`는 빠른 찾기(⌘K) 검색 필터라 데이터베이스 범위가 아니다(검색 계획).

**참고 원본(포팅 기준):** litpage f55fead, 저장소 밖 `C:\Users\sentinel\Desktop\기획\litpage-ref`(읽기만, 실행·설치 금지). 화면이 부르는 RPC 이름·인자·응답 모양은 `frontend/apps/web/src`의 `features/database/advanced/RelationPicker.tsx`·`RelationConfig.tsx`, `chrome/LinkedSourcePicker.tsx`·`NewDatabasePanel.tsx`, `sources/ManageSources.tsx`, `actions.ts`(`duplicateRows`, `applyTemplate`, `duplicateTemplate`), `duplicate.ts`(`nc_copy`), `uniqueIdRoute.tsx`, `permissions/share.tsx`·`PropertyAccess.tsx`, `lock.ts`, `views/feed/FeedSocial.tsx`, `automations/api.ts`, `features/home/MyTasksPage.tsx`, `features/page/PageMenu.tsx`·`pageActions.ts`, `features/shell/Topbar.tsx`, `features/settings/sections/features.tsx`에서 확인했다. 공유 코드는 이 저장소의 `frontend/packages/shared/src`와 원본이 같다(`brand.ts`, `database/schema.ts`만 다름 — 이번 포팅 대상 아님).

## 이번 계획의 결정 [제안]

- **서버는 쿼리·수식·롤업을 계산하지 않는다(원본과 같음).** 원본 화면은 `useViewQuery` → `runQuery`로 직접 계산하고, 서버 계산 RPC(`queryRows`, `exportCollectionViewCsv`)는 화면 어디에서도 부르지 않는다. 그래서 수식 엔진(공유 `formula/` 약 3,500줄)·필터·정렬·그룹·집계의 Python 포팅도, 원본 TS를 Node로 돌려 비교하는 테스트도 필요 없다. 서버가 판단에 쓰는 값은 사람 속성·만든 사람(행 단위 규칙·속성 권한 예외), 관계 ID(하위 항목·관계 상한), 날짜 속성의 시작 값(내 작업 정렬)뿐이고 모두 저장된 값을 그대로 읽는다.
- **서버가 쓰는 공유 로직만 Python으로 옮긴다.** `access.ts`(행 단위 규칙, 만들기 권한, 잠금 판정), `propertyAccess.ts`(속성 역할·가리기), `subitems.ts`의 트리 함수, `relation/index.ts`의 `encodeRelation`, `automation/templateVars.ts`. 테스트는 원본 vitest `frontend/packages/shared/src/database/structure.test.ts`의 "property access redaction"·"page-level rules and sub-item links" 케이스를 그대로 옮기고(`test_textmerge.py`처럼 "옮긴 테스트" 주석), 그 밖은 원본 코드대로 계산한 기대값을 리터럴로 적는다. 백엔드 테스트는 Node를 부르지 않는다. 기대값이 애매하면 진행자가 저장소의 `frontend/packages/shared`에서 vitest 임시 파일로 확인하고(커밋하지 않음) 결과를 리터럴로 옮긴다.
- **이번 계획의 서버 쓰기는 모두 출처 없이 방송한다(원본과 다름).** 원본은 `importCsvToCollection`·`applyDatabaseTemplate`·`duplicateBlock`·`duplicateDatabase`에서 요청한 탭 ID를 출처로 넘겨, 요청한 탭이 메아리를 버린다. `importCsvToCollection`·`duplicateBlock`은 응답에 레코드 맵이 없어서 원본에서는 가져온 행·복제한 템플릿이 새로고침 전까지 요청한 탭에 보이지 않는다(초대·멤버 계획 Task 12에서 같은 문제를 겪음). 이 RPC들은 클라이언트가 이미 가진 편집을 대신 적용하는 경로가 아니므로 `apply_transactions(..., origin_client_id=None)`으로 쓴다.
- **사용자를 대신하는 서버 쓰기는 `apply_transactions`(guard 전체 검사)로 한다.** 원본은 서버가 만든 쓰기(`client=false`)에서 작성자 도장·목록 검사를 건너뛰고, 잠금·속성 규칙은 `userInitiated`일 때만 적용한다. 이 저장소의 guard는 항상 클라이언트 기준으로 검사한다. 서버가 만드는 연산은 작성자를 이미 그 사용자로 채우고 읽을 수 있는 레코드만 가리키므로 결과는 같고 더 엄격하다. `userInitiated` 구분은 옮기지 않는다.
- **저장 직전 단계(원본 `onBeforePersist`)를 `apply.py`에 둔다.** 순서: 권한 검사(`finalize`) → 팀 사이드바 맞추기 → 복제 표시가 붙은 데이터 소스의 행 복사(`nc_copy`, Task 9) → 행 기본값(고유 ID·만든 사람·지운 제한 속성 값 정리, Task 6) → 모양 검사 → 저장. 복사가 먼저라서 복사된 행도 새 데이터 소스의 고유 ID를 받는다.
- **고유 ID 카운터는 새 테이블 `auto_increment_counters`(Alembic `0004`)에 둔다.** 번호는 다시 쓰지 않는다(원본과 같음). 레코드에 두면 모든 사람에게 방송되고 클라이언트가 고칠 수 있다.
- **템플릿 변수의 시간대:** `user_settings.settings.time_zone`이 올바르지 않거나 없으면 `Asia/Seoul`(원본은 서버 시스템 시간대; 사내 기본값과 샘플 계정의 기본값이 `Asia/Seoul`). **내 작업 마감일 정렬**도 날짜만 있는 값은 `Asia/Seoul` 자정으로 본다.
- **화면이 열자마자 부르는 범위 밖 RPC는 임시 응답을 준다.** `getAutomations`(빈 목록, 편집 불가와 한국어 안내, 자동화 계획에서 실제 구현), `getFeedViews`(빈 `views`, 페이지 조회 기록이 아직 없음). 둘 다 화면이 실패를 삼키지만 응답 모양을 맞춰 두면 화면이 원본 빈 상태와 같아진다.
- **원본의 요청 횟수 제한(복제 시간당 50,000블록)과 행 접근 결과 60초 캐시는 옮기지 않는다.** 한 요청 안에서만 `Lookup.memo`에 기억한다(사내 규모).
- **화면 문구는 이번에 바꾸지 않는다.** 데이터베이스 화면 문구 상당수가 영어(`Imported N rows`, `Duplicated` 등)지만 가져온 화면 전체의 문제라 따로 다룬다. 서버가 새로 내는 오류 문구·이름 기본값은 한국어다.

## Global Constraints

- 화면에 새로 보이는 문구와 서버 오류 메시지는 모두 한국어. 제품 이름은 `CoolNotion!`. 이름 기본값은 `제목 없음`, CSV 새 열 기본 이름은 `열 {번호}`. guard 내부 거절 사유(서버 기록에만 남고 화면에는 정해진 문구가 감)는 원본 영어 그대로 둔다(옮긴 테스트가 그 문구를 본다).
- Python 3.15 시스템 인터프리터, uv `python-preference = "only-system"`. **새 Python 패키지는 넣지 않는다.** 시간대는 표준 `zoneinfo`(Windows에서는 이미 설치된 `tzdata`).
- 이 PC는 애플리케이션 제어 정책 때문에 `uv run alembic`, `uv run pytest` 같은 실행 파일 호출이 막힌다. 항상 `python -m` 형식을 쓴다.
  - 백엔드 테스트: `uv run --directory backend python -m pytest -q -p no:cacheprovider` (파일 하나만이면 뒤에 `tests/test_x.py`)
  - 마이그레이션: `uv run --directory backend python -m alembic upgrade head`
  - 화면 테스트: `pnpm --dir frontend/apps/web test`, 타입 검사: `pnpm --dir frontend/apps/web typecheck` (이번 계획은 화면 코드를 고치지 않으므로 Task 11 전에 한 번만 확인)
- 사람은 계정 ID(`users.id` = `lit_user` ID)로 구분한다. 로그인 방식(`app/auth/*`)은 고치지 않는다. 어떤 경로도 계정을 새로 만들지 않는다.
- 원본 프로토콜과 같은 모양: RPC는 `POST /api/rpc/{name}`, 각 RPC의 응답 최상위 키는 Task마다 적은 원본 값 그대로. 레코드 맵은 `RecordMapBuilder`로 만든다.
- 레코드 쓰기 통로는 둘뿐이다. 사용자를 대신하는 쓰기는 `app.databases.common.apply_as_user`(Task 8, 안에서 `apply_transactions`)로, 그 밖의 서버 쓰기는 `ServerWrite`로. RPC 처리 함수에서 `put_record`·`seed.save`를 직접 부르지 않는다. 이번 계획의 서버 쓰기는 모두 **출처 없이**(`origin_client_id=None`, `ServerWrite(ctx.db)`) 방송한다.
- 권한은 서버가 확인한다. 오류는 기존 클래스로: 401 `UnauthorizedError("로그인이 필요합니다.")`, 400 `ValidationError`, 403 `PermissionDenied`, 404 `NotFoundError`, 413 `PayloadTooLargeError`.
- 기존 규칙을 깨지 않는다: 같은 워크스페이스 멤버가 아닌 사람에게는 `lit_user.email`을 빼고 보낸다. 일반 멤버에게는 space의 `invite_link_code`·`settings.member_requests`를 빼고 보낸다. 새로 넣는 가리기(속성 권한)는 그 뒤에 더해진다.
- 서버는 프로세스 하나(uvicorn 워커 1개). 원본의 요청 횟수 제한(`hit()`)·감사 기록(`audit()`)·검색 색인(`indexBlock`)·스냅샷은 옮기지 않는다.
- 비밀번호·토큰 값은 계획·코드·로그 어디에도 적지 않는다. 샘플 계정 비밀번호는 `backend/.env`의 `SAMPLE_USER_PASSWORD`를 읽는다.
- 임시 파일(pytest 캐시, 로그, 빌드 결과, 스크린샷)은 커밋하지 않는다. `git add`는 경로를 하나씩. 테스트는 `-p no:cacheprovider`로 돌린다.
- 테스트 도우미: `backend/tests/members_fixtures.py`(`call(client, name, body, headers=None)`, `as_user`, `add_now`, 픽스처 `mws`·`hooks`), `backend/tests/test_apply_changes.py`의 `op`·`tx`·`apply`. `applyChanges`는 같은 트랜잭션 ID를 다시 보내면 건너뛰고 200을 주므로 **호출마다 새 ID**(`tx()`의 기본값)를 쓴다.
- 커밋 단계마다 `AGENTS.md`대로 개발 로그 `docs/agent_dev_log/YYYY-MM-DD.md`(작업한 날짜)를 먼저 갱신하고 커밋한다. 이 계획의 작업별 커밋은 사용자가 일괄 승인했다(2026-11-30). 각 Step 5의 "승인을 받아"는 이 일괄 승인으로 충족된다. 구현 담당(서브에이전트)은 커밋하지 않고 변경만 남기며, 커밋은 진행자가 한다. 푸시는 따로 확인한다. 백엔드 개발 서버는 코드 변경 뒤 `--reload`가 믿을 만하지 않아 진행자가 다시 켠다.

## Review Focus

- **"접근 없음" 속성 값이 새는 길**: 속성 권한으로 숨긴 값이 `loadPage`·실시간 방송·`loadCollectionRows`·행 복제·블록 복제·템플릿 적용 응답 어디로도 나가면 안 되고, 숨긴 값을 모르는 사람이 행을 복제해도 그 값이 복사본에 따라가면 안 된다 → Task 3 `test_load_page_hides_no_access_values`·`test_realtime_view_redacts`, Task 7 `test_load_collection_rows_redacts`, Task 8 `test_duplicate_rows_leaves_hidden_values`, Task 9 `test_copy_leaves_hidden_values_and_rows`.
- **잠긴 데이터베이스**: 잠금 뒤에도 행 추가·편집과 직접 순서 바꾸기(`page_sort`)는 되고, 보기·필터·속성·데이터베이스 블록 바꾸기와 휴지통 보내기는 거절되며, 잠금 해제와 행 단위 규칙 변경은 돼야 한다 → Task 4 `test_locked_database_blocks_structure`.
- **행 단위 규칙으로만 들어온 사람**: 사람 속성에 들어간 행만 열리고 다른 행·데이터베이스 블록은 보이지 않으며, 규칙을 지우면 바로 접근을 잃어야 한다 → Task 2 `test_page_rule_gives_row_access_only`, `test_load_page_of_rule_row`.
- **고유 ID 재사용·충돌**: 마지막 행을 지운 뒤 새 행이 같은 번호를 받거나, 한 호출에서 만든 두 행이 같은 번호를 받거나, 클라이언트가 기존 번호를 바꾸면 안 된다 → Task 6 `test_new_rows_get_increasing_ids`, `test_ids_never_reused`, `test_existing_id_kept`.
- **하위 항목 순환과 큰 입력**: 자기 자신·순환·11단계 하위 항목, 10,001개 관계, 1.5MB 넘는 스키마, 10,001행 CSV, 20,000블록 넘는 복제는 저장 전에 거절돼야 한다(서버가 멈추거나 반쯤 저장되면 안 됨) → Task 5 `test_subitem_rules`·`test_relation_limit`·`test_schema_size_limit`, Task 8 `test_import_csv_too_large`, Task 9 `test_duplicate_too_large`.

---

### Task 1: 데이터베이스 공유 규칙 옮기기(순수 함수)

**Files:**
- Create: `backend/app/databases/__init__.py`, `backend/app/databases/rules.py`, `backend/app/databases/subitems.py`
- Test: `backend/tests/test_database_rules.py`

**Interfaces:**
- Consumes: `app.records.permissions.RANK`·`max_role`·`role_at_least`
- Produces (모두 DB를 열지 않는 순수 함수, 입력 dict를 바꾸지 않는다):
  - `rules.py` — 원본 `shared/database/access.ts`:
    - `DATABASE_BLOCK_TYPES = frozenset({"collection_view", "collection_view_page"})`, `def is_database_block(b: dict | None) -> bool`, `def is_database_locked(block: dict | None) -> bool` (`format.block_locked`가 참)
    - `def can_edit_database_content(role: str | None) -> bool` (`content_only_editor`이거나 `read_and_write` 이상)
    - `def create_permission_of(db_block: dict | None, user_id: str | None, space_member: bool) -> dict | None` — `can_create_pages_in_collection is True`인 항목 중 본인 `user_permission`이나 (멤버일 때) `space_permission`
    - `def page_access_rules_of(c: dict | None) -> list[dict]` — `permission_rules` 중 `property`·`role`이 문자열이고 `property`가 `schema`에 있는 것
    - `def row_people(row: dict, prop: dict | None, prop_id: str) -> list[str]` — `created_by`·`last_edited_by` 타입은 그 필드, `person`은 `["u", id]` 주석들
    - `def row_rule_role(row: dict, collection: dict, user_id: str) -> str`
  - `rules.py` — 원본 `shared/database/propertyAccess.ts`:
    - `PROPERTY_RANK = {"none": 0, "schema_only": 0.5, "reader": 1, "comment_only": 2, "content_only_editor": 2.5, "read_and_write": 3, "editor": 4}`, `MAX_RESTRICTED_PROPERTIES = 20`, `NON_RESTRICTABLE_TYPES = frozenset({"title", "created_by", "created_time", "last_edited_by", "last_edited_time", "auto_increment_id", "location", "place"})`
    - `def has_property_rule(prop: dict | None) -> bool`, `def restricted_property_ids(schema: dict | None) -> list[str]`, `def can_restrict_property(prop: dict | None, prop_id: str, subitem_ids: Sequence[str] = ()) -> bool`
    - `def group_ids_of(space: dict | None, user_id: str | None) -> list[str]` (`space.settings.groups`)
    - `def property_role_for(prop: dict | None, *, user_id: str | None, database_role: str, row_role: str | None = None, group_ids: Sequence[str] = (), row: dict | None = None, schema: dict | None = None) -> str` — 원본 `ownPropertyRole` 그대로(역할 상한 `roleCaps`는 에이전트용이라 옮기지 않는다)
    - `def is_empty_property_value(v: Any) -> bool`, `def can_see_property(r) -> bool`, `def can_see_property_values(r) -> bool`, `def can_edit_property_values(r) -> bool`, `def can_edit_property_settings(r) -> bool`
    - `def schema_with_deleted(schema: dict | None, deleted: Any) -> dict` — 바뀔 것이 없으면 받은 `schema` 객체 그대로
    - `def redact_row_properties(row: dict, schema: dict, *, user_id, database_role, row_role=None, group_ids=(), deleted=None, orphans=False) -> dict` — 가릴 것이 없으면 받은 `row` 객체 그대로(`is`로 같음), 있으면 `properties`만 바꾼 사본
    - `def redact_schema(schema: dict, *, user_id, database_role, group_ids=()) -> dict` — 가릴 것이 없으면 같은 객체
  - `subitems.py` — 원본 `shared/database/subitems.ts`·`relation/index.ts`:
    - `SUBITEM_MAX_DEPTH = 10`, `@dataclass(frozen=True) class SubitemConfig: property: str; inverse: str`
    - `def relation_ids(row: dict | None, prop_id: str) -> list[str]` (`["p", id, ...]` 주석들)
    - `def subitem_config_of(collection: dict | None) -> SubitemConfig | None`
    - `def parent_id_of(row, cfg) -> str | None`, `def child_ids_of(row, cfg) -> list[str]`, `def parent_map(rows: list[dict], cfg) -> dict[str, str]`(순환은 끊는다), `def descendant_ids(root_ids: list[str], parent: dict[str, str]) -> list[str]`
    - `def subitem_link_problem(child_id: str, parent_id: str, parent_of: Callable[[str], str | None], height_of: Callable[[str], int]) -> str | None` — 원본 영어 문구 그대로
    - `def encode_relation(ids: list[str], space_id: str | None = None) -> list`

- [ ] **Step 1: 실패하는 테스트 작성** — `test_database_rules.py`(맨 위 주석: `frontend/packages/shared/src/database/structure.test.ts`의 "property access redaction"·"page-level rules and sub-item links"를 옮긴 테스트와 추가 케이스):
  - 옮긴 케이스 다섯 개를 이름만 snake_case로: `test_hides_values_and_properties_by_role`(`redact_row_properties(...) is row`, `redact_schema(...) is s` 포함), `test_masks_deleted_properties_and_drops_orphans`(`is_empty_property_value([])`·`([[""]])` 참, `([["No"]])`·`([["‣", [["u", "x"]]]])` 거짓 포함), `test_knows_which_properties_can_carry_a_rule`, `test_gives_the_widest_matching_rule_role`(`page_access_rules_of` 길이 2, u1 `read_and_write`, u2 `reader`, u3 `none`), `test_refuses_self_links_loops_and_deep_trees`(`cannot contain itself`, 대소문자 무시 `cycle`, `None`, 10단계 아래 연결은 `None`이 아님)
  - `test_property_overrides`: `pay = {"type": "number", "property_permissions": {"default_access": "reader", "overrides": [{"type": "user_permission", "user_id": "u2", "role": "content_only_editor"}, {"type": "group_permission", "group_id": "g1", "role": "none"}, {"type": "collection_property_permission", "property_info": {"property_id": "own", "type": "person"}, "role": "content_only_editor"}]}}`, 스키마에 `own`(person). `database_role="reader"`일 때 u3 → `reader`, u2 → `content_only_editor`, `group_ids=["g1"]`인 u4 → `none`, 행 `own`에 u3이 있으면 u3 → `content_only_editor`, `database_role="editor"` → `editor`, `database_role="none"`·`row_role="none"` → `none`, `default_access: "inherit"`·`database_role="comment_only"` → `comment_only`
  - `test_create_permission_of`: `[{"type": "space_permission", "role": "none", "can_create_pages_in_collection": True}]` → 멤버면 그 항목, 아니면 `None`. u2 `user_permission`(`can_create_pages_in_collection` 없음) → `None`
  - `test_lock_and_content_roles`: `is_database_locked({"format": {"block_locked": True}})` 참, `can_edit_database_content("content_only_editor")` 참, `("comment_only")` 거짓, `("read_and_write")` 참
  - `test_subitem_config_and_tree`: `{"id": "c", "schema": {"kids": {"type": "relation", "collection_id": "c", "property": "par"}, "par": {"type": "relation", "collection_id": "c", "property": "kids"}}, "format": {"subitem_property": "kids"}}` → `SubitemConfig("kids", "par")`. `collection_id`가 다른 곳이면 `None`. 행 a←b←c와 순환 x↔y로 `parent_map` → `{"b": "a", "c": "b"}`에 x·y 중 순환을 이루는 링크는 없음, `descendant_ids(["a"], ...)`의 집합 `{"b", "c"}`
  - `test_encode_relation`: `encode_relation(["a", "b"], "s") == [["‣", [["p", "a", "s"]]], [","], ["‣", [["p", "b", "s"]]]]`, `relation_ids`로 되읽으면 `["a", "b"]`
- [ ] **Step 2: 실패 확인** — `uv run --directory backend python -m pytest -q -p no:cacheprovider tests/test_database_rules.py` → import 오류로 FAIL
- [ ] **Step 3: 구현** — 위 Interfaces대로. 원본 함수 이름을 각 함수 docstring에 적는다.
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 전체 백엔드 테스트 PASS
- [ ] **Step 5: 커밋** — 개발 로그 갱신, 승인 후 `git add backend/app/databases/__init__.py backend/app/databases/rules.py backend/app/databases/subitems.py backend/tests/test_database_rules.py docs/agent_dev_log/YYYY-MM-DD.md` → `feat: 데이터베이스 공유 규칙(행 규칙·속성 권한·하위 항목) 옮기기`

### Task 2: 역할 계산에 데이터베이스 규칙 넣기(행 단위 규칙·내용 편집·만들기 권한)

**Files:**
- Create: `backend/app/databases/access.py`
- Modify: `backend/app/records/permissions.py` (`Lookup.memo`, `effective_role` 끝, `record_role`의 `collection`, 모듈 docstring의 "아직 옮기지 않은 것"에서 데이터베이스 항목 지움)
- Create: `backend/tests/db_fixtures.py` (테스트 도우미, 수집 대상 아님)
- Test: `backend/tests/test_database_roles.py`

**Interfaces:**
- Consumes: Task 1 `rules.*`, `permissions.Lookup`·`is_space_member`, `store.records`
- Produces:
  - `permissions.Lookup.memo: dict[Any, Any]` — 한 요청 안에서만 쓰는 계산 결과 기억(이번 계획의 모든 캐시는 여기에)
  - `access.py`:
    - `async def has_create_permission(lookup: Lookup, db_block: dict | None, user_id: str | None) -> bool`
    - `async def database_role_extension(lookup: Lookup, block_id: str, user_id: str | None, role: str) -> str` — 원본 `databaseRoleExtension`: 블록에서 위로 `collection`·`block` 부모를 500단계까지 따라가며, 지나는 데이터베이스의 행 단위 규칙으로 역할을 올리고(`row_rule_role`), 행 안이고 결과가 정확히 `content_only_editor`면 `read_and_write`, 시작 블록이 데이터베이스 블록이고 `reader` 미만인데 만들기 권한이 있으면 `reader`. 역할을 낮추지 않는다.
    - `async def some_row_reachable(lookup: Lookup, c: dict, user_id: str | None) -> bool` — 원본 `someRowReachable`: `records`에서 `tbl='block'`, `parent_id=c.id`, `alive`가 참이고 (`data->'permissions'`가 비어 있지 않은 배열이거나, 규칙이 있고 `user_id`가 `^[\w-]{1,64}$`이면 `data::text`에 `"<user_id>"`가 들어 있는) 행을 200개까지 골라 `effective_role != "none"`인 것이 하나라도 있으면 참. 결과는 `lookup.memo[("reach", c.id, user_id)]`
    - `async def collection_role(lookup: Lookup, c: dict | None, user_id: str | None) -> str` — 원본 `propaccess.ts` `collectionRole`: 부모 블록 역할, `none`이면 `some_row_reachable`일 때 `reader`
  - `permissions.effective_role`: 반복문 뒤에 `database_role_extension`을 부른다. 순환 import를 피하려고 함수 안에서 `from app.databases.access import database_role_extension`.
  - `permissions.record_role("collection")` → `collection_role`(같은 방법으로 함수 안에서 import). `collection_view`는 지금처럼 부모 블록 역할.
  - `db_fixtures.py`:
    - `async def private_page(client) -> str` — 지금 로그인한 사람의 `loadAccountData` 첫 `space_view.private_pages[0]`(환영 페이지)
    - `async def create_database(client, space_id: str, parent_id: str, *, schema: dict | None = None, rows: Sequence[dict] = (), full_page: bool = False, fmt: dict | None = None) -> dict` — `applyChanges` 한 번으로 화면 `createDatabase.ts`와 같은 연산(블록 `collection_view`(또는 `collection_view_page`) `set` + 부모 `content` `listAfter`, collection `set`(`schema` 기본 `{"title": {"name": "이름", "type": "title"}}`, `format`은 `fmt`), 표 보기 `set`과 블록 `view_ids`)과 행들(`{"title": str, "props": dict, "template": bool}` → `parent_table: "collection"`, `created_time` 1씩 증가, `is_template`)을 만든다. 200을 확인하고 `{"block", "collection", "view", "rows": [행 ID...]}`
    - `async def set_fields(db, table: str, id: str, **fields) -> dict` — 저장된 레코드에 필드를 덮어 `seed.save` 후 커밋(guard를 거치지 않는 준비용)
    - `async def add_permissions(db, block_id: str, *perms: dict) -> None` — `permissions` 목록 끝에 붙여 `set_fields`
    - `def person(*uids) -> list`(사람 속성 값), `def text(s) -> list`
    - 픽스처 `dbws(client, db, mws)` — `mws`에 u2·u3을 `editor` 멤버로 넣고(`add_now`), u1로 로그인한 상태에서 u1의 개인 페이지 ID를 `private`로 더해 돌려준다(개인 페이지 아래 데이터베이스는 공유한 사람만 볼 수 있다)

- [ ] **Step 1: 실패하는 테스트 작성** — `test_database_roles.py`(데이터베이스는 `dbws["private"]` 아래, 스키마 `{"title": ..., "own": {"name": "담당", "type": "person"}}`, 행 r1(`own` = u3)·r2(`own` 비어 있음). 역할은 `effective_role(Lookup(db), ...)`·`record_role(...)`으로 본다):
  - `test_content_editor_edits_rows`: 데이터베이스 블록에 u2 `content_only_editor` → 블록 역할 `content_only_editor`, r1 역할 `read_and_write`, r1 안의 텍스트 블록도 `read_and_write`
  - `test_page_rule_gives_row_access_only`: collection `permission_rules = [{"id": "x", "property": "own", "role": "read_and_write"}]` → u3의 r1 `read_and_write`, r2 `none`, 데이터베이스 블록 `none`, collection `record_role` `reader`. 규칙을 `[]`로 저장한 뒤 새 `Lookup`으로 → r1 `none`, collection `none`. 스키마에 없는 속성을 가리키는 규칙(`"property": "gone"`)은 아무 권한도 주지 않는다
  - `test_page_rule_role_is_widest`: 규칙 `own`→`reader`와 `created_by` 속성(`cb`)→`comment_only`, r1이 u3이 만든 행이고 `own`도 u3 → `comment_only`
  - `test_can_only_create_sees_database_not_rows`: 데이터베이스 블록에 `{"type": "user_permission", "user_id": u3, "role": "none", "can_create_pages_in_collection": True}` → 블록 `reader`, r1 `none`
  - `test_shared_row_makes_collection_readable`: r2 블록에 u3 `reader` 권한만 저장 → collection `record_role` `reader`, r1 `none`
  - `test_load_page_of_rule_row`: 규칙이 있을 때 u3로 로그인해 `loadPage(r1)` → `recordMap.block`에 r1이 있고 r2·데이터베이스 블록은 없으며 `recordMap.collection`의 그 collection 역할이 `reader`. `loadPage(private)` → `recordMap`에 블록 없음
- [ ] **Step 2: 실패 확인** — `uv run --directory backend python -m pytest -q -p no:cacheprovider tests/test_database_roles.py` → FAIL
- [ ] **Step 3: 구현** — 기존 `test_permissions.py`(특히 `record_role(lk, "collection", {"id": "col"}, "u1") == "none"`)가 그대로 통과해야 한다
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 전체 백엔드 테스트 PASS
- [ ] **Step 5: 커밋** — 개발 로그 갱신, 승인 후 `git add backend/app/databases/access.py backend/app/records/permissions.py backend/tests/db_fixtures.py backend/tests/test_database_roles.py docs/agent_dev_log/YYYY-MM-DD.md` → `feat: 데이터베이스 행 단위 규칙·내용 편집·만들기 권한을 역할 계산에 반영`

### Task 3: 속성 권한으로 보내는 레코드 가리기

**Files:**
- Create: `backend/app/databases/propaccess.py`
- Modify: `backend/app/records/recordmap.py` (`RecordMapBuilder.add`, 모듈 docstring), `backend/app/records/permissions.py` (`record_role`의 `discussion`·`comment`), `backend/app/realtime/access.py` (`DbAccess.view`)
- Test: `backend/tests/test_property_access.py`

**Interfaces:**
- Consumes: Task 1 `rules.*`, Task 2 `collection_role`·`Lookup.memo`·`db_fixtures`
- Produces (`propaccess.py`, 원본 `apps/server/src/propaccess.ts`):
  - `def deleted_schema_of(c: dict | None) -> dict | None`
  - `async def redact_database_record(lookup: Lookup, table: str, rec: dict, user_id: str | None, role: str | None = None) -> dict` — `block`: 행(`parent_table == "collection"`이고 `properties` 있음)만. 그 collection에 규칙 있는 속성이 없으면 스키마(지운 속성 포함)에 없는 키의 값만 뺀다(`title` 제외). 있으면 `redact_row_properties(..., database_role=부모 블록 역할, row_role=role 또는 행 역할, group_ids=group_ids_of(space), deleted=..., orphans=True)`. `collection`: 규칙 있는 속성이 있으면 `schema`·`deleted_schema`를 `redact_schema`(`database_role = role` 또는 `collection_role`). 그 밖은 `rec` 그대로. 바뀌면 사본, 아니면 같은 객체. collection별 "규칙 있음·알려진 속성 ID"는 `lookup.memo`에 기억
  - `async def row_value_role(lookup, row: dict, prop_id: str, user_id, *, database_role: str | None = None, row_role: str | None = None) -> str`
  - `async def can_see_row_value(lookup, row, prop_id, user_id) -> bool`
  - `async def writable_copy_values(lookup, source: dict, props: dict | None, user_id: str) -> dict | None` — 원본과 같이: 데이터베이스 역할이 `editor` 이상이면 그대로, 아니면 원본 행에서 볼 수 없었거나 새 페이지에서 편집할 수 없는 규칙 있는 속성 값을 뺀 사본
  - `async def property_thread_visible(lookup, d: dict | None, user_id) -> bool` — `discussion.property_id`가 있고 부모가 행이면 `can_see_row_value`
  - `RecordMapBuilder.add`: `lit_user`·`space` 처리 다음에 `block`·`collection`이면 `await redact_database_record(self.lookup, table, rec, self.user_id, r)`
  - `record_role("discussion")`: 역할이 `none`이 아니고 `property_id`가 있으면 `property_thread_visible`이 거짓일 때 `none`. `comment`도 부모 토론으로 같은 판단
  - `DbAccess.view`: `block`·`collection`이면 `SessionLocal()`로 연 `Lookup`으로 `redact_database_record`

- [ ] **Step 1: 실패하는 테스트 작성** — `test_property_access.py`(데이터베이스는 `dbws["private"]` 아래, 스키마 `title`, `pay`(number, `{"default_access": "none"}`), `note`(text, `{"default_access": "schema_only"}`), `open`(text), `own`(person). 행 r1·r2 모두 네 값이 있음. 데이터베이스 블록에 u2 `reader` 공유):
  - `test_load_page_hides_no_access_values`: u2의 `loadPage(private)` → 두 행 모두 `properties` 키가 `{"title", "open", "own"}`, collection `schema` 키에 `pay` 없음·`note` 있음. u1의 `loadPage` → 모든 값과 속성
  - `test_property_override_for_person`: `pay` 규칙에 `{"type": "user_permission", "user_id": u2, "role": "reader"}` → u2가 두 행의 `pay`를 받음
  - `test_dynamic_override_per_row`: `pay` 규칙에 `{"type": "collection_property_permission", "property_info": {"property_id": "own", "type": "person"}, "role": "reader"}`, r1 `own` = u2 → u2는 r1의 `pay`만 받고 r2의 `pay`는 없음
  - `test_orphan_values_dropped`: r1에 스키마에 없는 `ghost` 값을 `set_fields`로 넣음 → u1의 `loadPage`에도 `ghost` 없음. 규칙 있는 속성이 하나도 없는 다른 데이터베이스의 행에 넣은 `ghost`도 같다(가리기 없는 경로의 고아 값 제거)
  - `test_realtime_view_redacts(monkeypatch, test_engine)`: `monkeypatch.setattr(app.realtime.access, "SessionLocal", async_sessionmaker(test_engine, expire_on_commit=False))` 후 `await DbAccess().view("block", r1, u2)`에 `pay` 없음, `view("collection", c, u2)`의 `schema`에 `pay` 없음, u1이면 받은 객체와 같음
  - `test_property_thread_hidden`: r1에 `property_id: "pay"`인 토론과 댓글을 `set_fields`로 저장(r1 `discussions`에 연결) → u2의 `loadPage(r1)`에 그 토론·댓글이 없고 `record_role("discussion", d, u2) == "none"`. u1에게는 있음. `property_id`가 `open`이면 u2에게도 있음
- [ ] **Step 2: 실패 확인** — `uv run --directory backend python -m pytest -q -p no:cacheprovider tests/test_property_access.py` → FAIL
- [ ] **Step 3: 구현**
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 전체 백엔드 테스트 PASS(`test_recordmap.py`, `test_realtime_*.py` 포함)
- [ ] **Step 5: 커밋** — 개발 로그 갱신, 승인 후 `git add backend/app/databases/propaccess.py backend/app/records/recordmap.py backend/app/records/permissions.py backend/app/realtime/access.py backend/tests/test_property_access.py docs/agent_dev_log/YYYY-MM-DD.md` → `feat: 속성 권한으로 데이터베이스 값·속성 가리기`

### Task 4: 쓰기 규칙 1 — 잠금·내용 편집·만들기 권한·행 단위 규칙 변경

**Files:**
- Create: `backend/app/databases/dbaccess.py`
- Modify: `backend/app/records/guard.py` (`_decide`, `_parent_problem`, 모듈 docstring의 "옮기지 않은 것"에서 `dbaccess.ts` 지움)
- Test: `backend/tests/test_database_writes.py`

**Interfaces:**
- Consumes: Task 1 `rules.*`, Task 2 역할 계산, `guard.TxGuard`의 `user_id`·`created`·`get`·`role`
- Produces (`dbaccess.py`, 원본 `apps/server/src/dbaccess.ts`. `guard`를 import하지 않는다 — 형 표시는 `TYPE_CHECKING`, 값 비교는 자체 `_same`(정렬된 JSON)):
  - `LOCKED_MESSAGE = "This database is locked. Unlock it to change its views and properties."`
  - `UNDECIDED` — "의견 없음"을 뜻하는 모듈 상수(원본의 `undefined`). guard는 이것이면 기존 표 규칙을 계속 본다
  - `async def database_update_decision(g: "TxGuard", table: str, before: dict, after: dict, keys: set[str]) -> str | None | object` — 이번 Task 범위: `collection`의 `permission_rules`는 부모 블록 역할 `editor` 이상만(`"Only people with full access can change page-level access"`), 그 키만 바꾸면 잠금과 상관없음, 그 밖은 호스트가 잠겼고 이번 호출에서 만든 호스트가 아니면 `LOCKED_MESSAGE`. `collection_view`: `page_sort`만 바꾸면 `can_edit_database_content(부모 역할)`일 때 `None`(허용), 만들기 권한이 있고 이번 호출에서 만든 행을 끝에 붙이기만 하면 `None`, 아니면 `UNDECIDED`. 그 밖의 키는 호스트가 잠겼으면 `LOCKED_MESSAGE`. 데이터베이스 블록: 잠겼으면 `permissions`·`discussions`·`last_edited_*`·`parent_id`·`parent_table`·`moved` 외 키 → `format`은 `block_locked`·`block_locked_by` 외 변경이 있을 때만, `alive`는 `"Unlock this database before moving it to Trash."`, 나머지 `LOCKED_MESSAGE`. 행 `properties`는 Task 5에서 채우므로 지금은 `UNDECIDED`
  - `async def can_add_database_rows(g, c: dict) -> bool` — 이번 호출에서 만든 collection이거나, 부모 역할이 `can_edit_database_content`이거나, 호스트 블록에 만들기 권한
  - `guard._decide`: 기존 레코드 수정에서 `"id"` 검사 다음, `match table` 전에 `database_update_decision`을 부르고 `UNDECIDED`가 아니면 그 값을 돌려준다
  - `guard._parent_problem("block", parent_table="collection")`: `not role_at_least(collection 역할, "read_and_write") and not await can_add_database_rows(self, c)`일 때만 거절

- [ ] **Step 1: 실패하는 테스트 작성** — `test_database_writes.py`(`dbws` + `create_database`, 연산은 `op`·`tx`·`apply`):
  - `test_locked_database_blocks_structure`: u1이 데이터베이스 블록 `format` `update` `{"block_locked": True, "block_locked_by": u1}` → 200. 그 뒤 u1의: 보기 `format` 수정(필터) → 403, collection `schema` 새 속성 `set` → 403, 새 보기 만들기(보기 `set` + 블록 `view_ids` `listAfter`) → 403, 블록 `alive` `False` → 403, 행 만들기와 제목 수정 → 200, 보기 `page_sort`를 새 행이 끝에 붙은 목록으로 `set` → 200, collection `permission_rules` `update` → 200, 잠금 해제(`block_locked: False`) → 200, 해제 뒤 보기 수정 → 200
  - `test_content_editor_rows_only`: 블록에 u2 `content_only_editor` → u2의 행 만들기 → 200, 행 제목 수정 → 200, `page_sort` 순서 바꾸기 → 200, 보기 `format` 수정 → 403, `schema` 수정 → 403, 블록 제목 수정 → 403
  - `test_can_create_appends_only`: 블록에 u3 `{"role": "reader", "can_create_pages_in_collection": True}` → u3이 한 호출에서 행을 만들고 `page_sort` 끝에 붙임 → 200, 기존 행 순서 바꾸기 → 403, 기존 행 제목 수정 → 403
  - `test_page_rules_need_full_access`: 블록에 u2 `read_and_write` → u2의 `permission_rules` 수정 403, 행 제목 수정 200, u1의 `permission_rules` 수정 200
  - `test_reader_cannot_add_rows`: 블록에 u2 `reader` → 행 만들기 403
- [ ] **Step 2: 실패 확인** — `uv run --directory backend python -m pytest -q -p no:cacheprovider tests/test_database_writes.py` → FAIL
- [ ] **Step 3: 구현** — 기존 `test_apply_changes.py`가 그대로 통과해야 한다
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 전체 백엔드 테스트 PASS
- [ ] **Step 5: 커밋** — 개발 로그 갱신, 승인 후 `git add backend/app/databases/dbaccess.py backend/app/records/guard.py backend/tests/test_database_writes.py docs/agent_dev_log/YYYY-MM-DD.md` → `feat: 데이터베이스 잠금·내용 편집·만들기 권한 쓰기 규칙`

### Task 5: 쓰기 규칙 2 — 속성 권한·스키마 검사·하위 항목·관계 상한

**Files:**
- Modify: `backend/app/databases/dbaccess.py`, `backend/app/records/guard.py` (`finalize`)
- Test: `backend/tests/test_database_schema_rules.py`

**Interfaces:**
- Consumes: Task 1 `rules.*`·`subitems.*`, Task 4 `database_update_decision`
- Produces (`dbaccess.py`, 원본과 같은 문구):
  - `MAX_PROPERTIES = 500`, `MAX_RELATED_PAGES = 10_000`, `ID_PREFIX = re.compile(r"^[A-Za-z][A-Za-z0-9-]{1,9}$")`, `NO_PROPERTY_ACCESS = "You don’t have access to edit this property"`, `SCHEMA_SIZE_LIMIT = 1_572_864`, `def schema_size(schema: dict | None) -> int` (`json.dumps(schema or {}, ensure_ascii=False, separators=(",", ":"))`의 UTF-8 바이트 수)
  - `database_update_decision`에 추가: `collection`의 `schema` 변경 → `unique_id_schema_problem`(ID 속성 둘 이상, 속성 500개 초과로 늘림, 검증 속성 둘 이상, ID 타입 바꾸기·다른 타입을 ID로, 잘못된 접두어) 다음 `property_schema_problem`(규칙 변경은 부모 역할 `editor`만, 규칙을 못 거는 속성, 규칙 있는 속성의 설정은 `can_edit_property_settings`, 규칙 있는 속성 20개 초과로 늘림), `deleted_schema` 변경 → `deleted_schema_problem`(규칙 변경은 `editor`만, 살아 있는 스키마·이전 `deleted_schema`에 없던 ID는 `"This property can’t be restored"`). 행(`parent_table == "collection"`) `properties` 변경 → `subitem_problem` → `relation_limit_problem` → `property_value_problem`, 문제가 없으면 `UNDECIDED`(기본 행 편집 검사로 이어짐)
  - `async def check_created_record(g, table: str, rec: dict, moved: bool) -> str | None` — 만들거나 옮겨 들어온 행이면 `property_value_problem(g, {"properties": {}}, rec, entering=True)`(빈 값은 통과, 이번 호출에서 만든 collection은 검사 안 함, 데이터베이스 역할 `editor` 이상은 통과)
  - `guard.finalize`: 만든·옮긴 레코드 반복에서 `_parent_problem` 다음에 `check_created_record(self, ch.table, r, key not in self.created)`. 두 번째 반복(목록 검사)에서 `collection`의 `schema`가 저장값과 다르고 `schema_size`가 상한을 넘으며 저장값보다 커졌으면 `"The database’s properties are too large"`

- [ ] **Step 1: 실패하는 테스트 작성** — `test_database_schema_rules.py`(Task 3과 같은 스키마에 `pay` 규칙은 `{"default_access": "reader"}`. 블록에 u2 `read_and_write`):
  - `test_property_access_rule_full_access_only`: u2가 `["schema", "open", "property_permissions"]` `set` → 403, u1 → 200. u1이 `title`에 규칙 → 403. u1이 규칙 있는 속성 21개를 만드는 `schema` 수정 → 403
  - `test_restricted_property_settings`: u2가 `pay` 이름 바꾸기 → 403. `pay` 규칙에 u2 `read_and_write` 예외를 넣은 뒤 → 200
  - `test_restricted_values`: u2의 r1 `pay` 수정 → 403, r1 `title` 수정 → 200, `pay` 값이 있는 새 행 → 403, `pay`가 `[[""]]`인 새 행 → 200. `pay`에 u2 `content_only_editor` 예외 → r1 `pay` 수정 200
  - `test_deleted_schema_rules`: u2가 `pay`를 `deleted_schema`로 옮기며 규칙을 바꿈 → 403. u1이 어디에도 없던 ID `zz`를 `deleted_schema`에 넣음 → 403. u1이 `pay`를 규칙 그대로 `deleted_schema`로 옮김 → 200
  - `test_unique_id_schema`: u1이 `auto_increment_id` 속성 `id1`(접두어 `TASK`) 추가 → 200, 둘째 ID 속성 → 403, `id1` 타입을 `text`로 → 403, `open`을 ID로 → 403, 접두어 `1AB` → 403
  - `test_subitem_rules`: 하위 항목 켜기(스키마 `kids`·`par` 관계 쌍 + collection `format.subitem_property = "kids"`, u1이 `set_fields`로 준비) 뒤 u1의: r1 `par`에 r1 → 403, r1 `par` = r2 그리고 r2 `par` = r1(두 호출) → 둘째 403, 행 n0…n10(11개)을 차례로 부모-자식으로 이은 연결은 모두 200이고 12번째 행을 n10 아래로 넣으면 403(옮긴 vitest의 "too-deep" 경계와 같음)
  - `test_relation_limit`: 관계 속성 `rel`에 10,001개 페이지 ID(`encode_relation`) → 403, 10,000개 → 200
  - `test_schema_size_limit`: u1이 수식 속성 `{"type": "formula", "formula": {"expression": "a" * 1_600_000}}` 추가 → 403
- [ ] **Step 2: 실패 확인** — `uv run --directory backend python -m pytest -q -p no:cacheprovider tests/test_database_schema_rules.py` → FAIL
- [ ] **Step 3: 구현**
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 전체 백엔드 테스트 PASS
- [ ] **Step 5: 커밋** — 개발 로그 갱신, 승인 후 `git add backend/app/databases/dbaccess.py backend/app/records/guard.py backend/tests/test_database_schema_rules.py docs/agent_dev_log/YYYY-MM-DD.md` → `feat: 속성 권한·스키마·하위 항목·관계 상한 쓰기 규칙`

### Task 6: 서버가 정하는 행 값(고유 ID·만든 사람 기본값·지운 제한 속성 값 정리)

**Files:**
- Create: `backend/alembic/versions/0004_auto_increment_counters.py`
- Create: `backend/app/databases/rowdefaults.py`
- Modify: `backend/app/records/apply.py` (`_apply_locked`의 저장 직전 단계)
- Test: `backend/tests/test_row_defaults.py`

**Interfaces:**
- Consumes: Task 1 `has_property_rule`·`schema_with_deleted`, `apply.Change`(함수 안에서 import, `teamsync.py`와 같은 방법), `store.get_record`·`children_of`
- Produces (원본 `rowdefaults.ts`):
  - 테이블(Alembic `0004`, down_revision `0003`; SQLAlchemy Core `Table`은 `rowdefaults.py`에 두고 `Base.metadata`에 등록): `auto_increment_counters(collection_id text, property_id text, next bigint not null, PK(collection_id, property_id))`
  - `def id_number(v: Any) -> int | None` — `[["12"]]` → 12, 앞의 숫자 아닌 글자는 무시, 양의 정수만
  - `async def apply_row_defaults(db: AsyncSession, user_id: str, changed: dict[str, "Change"]) -> None` — `changed`를 제자리에서 고친다. (1) 행(`parent_table == "collection"`, `alive`가 거짓 아님)마다: 저장된 값과 부모가 다르거나 없으면 새 행. 새 행은 템플릿이 아니면 `default == "created_by"`인 빈 사람 속성에 `[["‣", [["u", created_by_id 또는 user_id]]]]`, ID 속성이 있으면 나중에 번호. 기존 행은 저장된 ID가 있으면 그 값으로 되돌리고, 처음 번호가 생기면 카운터를 그 번호 + 1 이상으로 올림. (2) 새 행을 `created_time` 순으로 번호 매김: 템플릿 행은 ID 값을 지움, 아니면 카운터(없으면 `changed`에 없는 저장된 행의 가장 큰 번호 + 1)에서 받고 카운터 + 1. (3) collection마다 저장값 대비 (살아 있는 스키마 + `deleted_schema`)에서 사라진 규칙 있는 속성이 있으면 그 collection의 저장된 행(이번 호출 값 우선)에서 그 값을 지운 변경을 `changed`에 넣는다
  - `async def row_by_unique_id(db, collection_id: str, prop_id: str, n: int) -> dict | None` — 살아 있고 템플릿이 아닌 행 중 그 번호
  - `apply._apply_locked`: `team_sidebar_changes` 반영 다음, 모양 검사 전에 `await apply_row_defaults(db, user_id, changed)`

- [ ] **Step 1: 실패하는 테스트 작성** — `test_row_defaults.py`(데이터베이스는 u1의 개인 페이지 아래, 스키마에 `uid`(`auto_increment_id`, 접두어 `TASK`)):
  - `test_migration_creates_counters(test_database_url_env)`: `test_migrations.py`처럼 `python -m alembic upgrade head` 뒤 `auto_increment_counters` 테이블이 있고 `downgrade base` 성공
  - `test_new_rows_get_increasing_ids`: 한 호출에서 행 둘(`created_time` 1, 2, 클라이언트 임시 값 `[["99"]]`) → 저장 값 `[["1"]]`, `[["2"]]`, 응답 `recordMap`에도 그 값. 다음 호출의 새 행 → `[["3"]]`
  - `test_ids_never_reused`: 3번 행 `alive: False` 뒤 새 행 → `[["4"]]`
  - `test_existing_id_kept`: u1이 1번 행 `uid`를 `[["50"]]`로 → 저장 값 `[["1"]]`
  - `test_id_property_added_later`: ID 속성 없이 행 둘을 만든 뒤 속성 추가, u1이 첫 행 `uid`를 `[["7"]]`로 → 저장 `[["7"]]`, 다음 새 행 → `[["8"]]`
  - `test_template_rows_have_no_id`: `is_template` 행에 `uid` 값을 보냄 → 저장된 행에 `uid` 키 없음
  - `test_person_default_created_by`: 사람 속성 `asg`에 `"default": "created_by"`, u2(블록에 `read_and_write` 공유)가 행을 만듦 → `asg == [["‣", [["u", u2]]]]`. 값을 넣어 만들면 그 값 그대로
  - `test_removed_restricted_property_values_purged(hooks)`: 규칙 있는 `pay`에 값이 있는 행 둘, u1이 `schema`에서 `pay`를 지움(`deleted_schema` 없이) → 저장된 두 행에 `pay` 없음, 두 행이 방송 변경에 있음. 규칙 없는 속성을 지우면 값은 행에 남음
  - `test_row_by_unique_id`: 2번 행을 `row_by_unique_id(db, c, "uid", 2)`로 찾고, 없는 번호는 `None`
- [ ] **Step 2: 실패 확인** — `uv run --directory backend python -m pytest -q -p no:cacheprovider tests/test_row_defaults.py` → FAIL
- [ ] **Step 3: 구현** — 마이그레이션, 테이블, 훅
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 전체 백엔드 테스트 PASS. 개발 DB도 `uv run --directory backend python -m alembic upgrade head`(0003 → 0004)
- [ ] **Step 5: 커밋** — 개발 로그 갱신, 승인 후 `git add backend/alembic/versions/0004_auto_increment_counters.py backend/app/databases/rowdefaults.py backend/app/records/apply.py backend/tests/test_row_defaults.py docs/agent_dev_log/YYYY-MM-DD.md` → `feat: 고유 ID 번호·만든 사람 기본값을 서버가 정하기`

### Task 7: 데이터베이스 읽기 RPC와 임시 응답

**Files:**
- Create: `backend/app/databases/common.py`, `backend/app/databases/reads.py`
- Modify: `backend/app/main.py` (`import app.databases.reads  # noqa: F401`), `backend/app/records/handlers.py` (임시 응답 `getAutomations`·`getFeedViews`)
- Modify: `backend/tests/test_pages.py` (`STUB_KEYS`)
- Test: `backend/tests/test_database_reads.py`

**Interfaces:**
- Consumes: Task 2 `collection_role`·`effective_role`, Task 3 가리기(`RecordMapBuilder`), Task 6 `row_by_unique_id`, Task 1 `row_people`, `richtext.to_plain_text`
- Produces:
  - `common.py`: `def require_user(ctx: RpcContext) -> str`, `async def rows_of(db, collection_id: str) -> list[dict]` — `parent_table == "collection"`, `alive`가 참, `is_template`이 아닌 행을 `created_time`(같으면 ID) 순으로
  - `reads.py`(원본 응답 모양):
    - RPC `loadCollectionRows {collectionId, limit}` → `{"recordMap", "total"}` (원본 `relations.ts`): collection이 없거나 `alive is False`이거나 `collection_role`이 `none`이면 404 `데이터베이스를 찾을 수 없습니다.`. collection, 호스트 블록, `rows_of` 앞에서 `min(limit or 1000, 5000)`개. `total`은 전체 행 수에서 이번에 담은 행 중 레코드 맵에 들어가지 못한(볼 수 없는) 수를 뺀 값
    - RPC `searchDataSources {spaceId, query, limit}` → `{"results": [{"collectionId", "blockId", "name"}], "recordMap"}` (원본 `database.ts`): 멤버가 아니면 `{"results": [], "recordMap": {}}`. 그 공간의 살아 있는 `collection_view`·`collection_view_page` 블록을 `last_edited_time` 내림차순으로, 볼 수 있는 블록마다 그 블록이 가진 데이터 소스(`owned_collections_of`: 블록 `collection_id`, `format.collection_pointers`, 블록 아래 보기의 `collection_pointer` 중 `parent_id`가 그 블록이고 살아 있는 것)를 `min(max(limit or 50, 1), 200)`개까지. 이름(`to_plain_text`, 비면 `제목 없음`)에 검색어(다듬어 소문자, 200자)가 들어 있는 것. 레코드 맵에 collection·블록·블록의 보기들. `owned_collections_of`는 Task 9 `copy.py`도 쓰므로 `common.py`에 `async def owned_collections_of(lookup: Lookup, b: dict) -> list[dict]`로 둔다
    - RPC `getMyTasks {spaceId, limit}` → `{"databases": [{"collectionId", "blockId", "name", "statusProperty", "assigneeProperty", "dueProperty"}], "taskIds", "recordMap"}` (원본 `dbstruct.ts`): 그 공간의 살아 있는 collection 중 `format.app_config_uri == "litpage://tasks_collection"`이고 부모 블록을 볼 수 있으며 담당자 속성(`format.app_uri_map["litpage://tasks/assign_property"]`, 스키마에 있을 때)이 있는 것 최대 10개(상태 `.../status_property`, 마감 `.../due_date_property`도 같은 방법, 없으면 키를 뺀다). 행 중 `row_people`에 본인이 있고 볼 수 있는 것을 마감 시작 시각(`def due_ms(row: dict, prop_id: str | None) -> float` — 첫 `["d", {...}]`의 `start_date`·`start_time`·`time_zone`, 시간대가 없거나 잘못되면 `Asia/Seoul`, 값이 없으면 `math.inf`) 오름차순, 같으면 `last_edited_time` 내림차순으로 `min(max(limit or 200, 1), 500)`개
    - RPC `resolveUniqueId {uid, spaceId}` → `{"pageId", "spaceId", "recordMap"}` (원본 `dbstruct.ts`): `^([A-Za-z][A-Za-z0-9-]{0,9})-(\d{1,9})$`(앞뒤 공백 제거)가 아니면 404 `페이지를 찾을 수 없습니다.`. `records`에서 `tbl='collection'`, `alive`, `data::text`에 `"auto_increment_id"`가 들어 있는 것 2000개 중 접두어(대문자 비교)가 같은 ID 속성의 `row_by_unique_id`로 찾은, 볼 수 있는 행. 여럿이면 `spaceId`가 같은 것 먼저. 없으면 404(같은 문구)
  - `handlers.py` 임시 응답(로그인 필요): `getAutomations` → `{"automationIds": [], "canEdit": False, "editProblem": "자동화는 아직 지원하지 않습니다.", "role": <collection 부모 블록 역할, 없으면 "none">, "webhooksAllowed": False, "recordMap": {"__version__": 3}}`(자동화 계획에서 실제 구현), `getFeedViews` → `{"views": {}, "recordMap": {"__version__": 3}}`(페이지 조회 기록이 생기면 실제 구현)

- [ ] **Step 1: 실패하는 테스트 작성**
  - `test_pages.py` `STUB_KEYS`에 `"getAutomations": {"automationIds", "canEdit", "editProblem", "role", "webhooksAllowed", "recordMap"}`, `"getFeedViews": {"views", "recordMap"}` 추가
  - `test_database_reads.py`(데이터베이스 D는 u1의 개인 페이지 아래 행 3개와 템플릿 행 1개, 블록에 u2 `reader`):
    - `test_load_collection_rows`: u2 → `total == 3`, `recordMap.block`에 행 3개와 호스트 블록, 템플릿 행 없음, collection 있음. `limit: 1` → 행 1개, `total == 3`. u3(공유 없음) → 404, 없는 ID → 404, 비로그인 → 401
    - `test_load_collection_rows_redacts`: `pay` `{"default_access": "none"}`이면 u2가 받은 행에 `pay` 없음
    - `test_load_collection_rows_rule_only`: 행 단위 규칙으로 u3이 r1만 → 200, `total == 1`, `recordMap.block`의 행은 r1만
    - `test_search_data_sources`: u1이 팀 홈 아래 `프로젝트`·`작업` 데이터베이스를 만듦 → u2의 `{"query": "프로"}` → `results == [{"collectionId", "blockId", "name": "프로젝트"}]`(D는 u2가 볼 수 있으면 이름이 맞을 때만). 이름 없는 collection → `제목 없음`. u4(비멤버) → `{"results": [], "recordMap": {}}`. u3은 D가 안 나옴. `limit: 1` → 1개
    - `test_get_my_tasks`: 작업 데이터베이스(`format = {"app_config_uri": "litpage://tasks_collection", "app_uri_map": {"litpage://tasks/assign_property": "asg", "litpage://tasks/due_date_property": "due"}}`)에 u2 담당 행 셋(마감 `2026-12-03`, `2026-12-01`, 없음)과 u3 담당 행 → u2의 `taskIds`가 `[12-01 행, 12-03 행, 마감 없는 행]`, `databases[0]`의 `assigneeProperty == "asg"`·`dueProperty == "due"`·`"statusProperty"` 키 없음. 담당자 역할이 없는 작업 데이터베이스는 `databases`에 없음
    - `test_resolve_unique_id`: `uid` 속성(접두어 `TASK`)이 있는 D의 2번 행 → u2의 `{"uid": "TASK-2"}`·`{"uid": " task-2 "}` → `pageId == 2번 행`. `TASK-99` → 404, `TASK2` → 404, u3 → 404
- [ ] **Step 2: 실패 확인** — `uv run --directory backend python -m pytest -q -p no:cacheprovider tests/test_database_reads.py tests/test_pages.py` → FAIL
- [ ] **Step 3: 구현**
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 전체 백엔드 테스트 PASS
- [ ] **Step 5: 커밋** — 개발 로그 갱신, 승인 후 `git add backend/app/databases/common.py backend/app/databases/reads.py backend/app/main.py backend/app/records/handlers.py backend/tests/test_pages.py backend/tests/test_database_reads.py docs/agent_dev_log/YYYY-MM-DD.md` → `feat: 관계 행 읽기·데이터 소스 검색·내 작업·고유 ID 찾기`

### Task 8: 행 복제와 CSV 가져오기

**Files:**
- Modify: `backend/app/databases/common.py` (`apply_as_user`, `record_map_of`)
- Create: `backend/app/databases/rows.py`
- Modify: `backend/app/main.py`
- Test: `backend/tests/test_database_rows.py`

**Interfaces:**
- Consumes: `apply.apply_transactions`·`TransactionError`, Task 1 `subitems.*`·`can_edit_database_content`, Task 3 `writable_copy_values`, Task 7 `rows_of`, `pages.child_blocks`
- Produces:
  - `common.py`:
    - `async def apply_as_user(ctx: RpcContext, user_id: str, space_id: str | None, ops: list[dict]) -> list[Change]` — 트랜잭션 하나(`{"id": new_id(), "spaceId": space_id or "", "operations": ops}`)로 `apply_transactions(ctx.db, user_id, [...], None)`. `TransactionError`면 사유를 `logger.info`로 남기고 403 → `PermissionDenied("이 작업을 할 권한이 없습니다.")`, 그 밖 → `ValidationError("잘못된 요청입니다.")`
    - `async def record_map_of(db, user_id: str, changes: list[Change]) -> dict`
  - `rows.py`:
    - `def parse_csv(text: str) -> list[list[str]]` — 원본 `parseCsv` 그대로(따옴표, `""`, CRLF, 모두 빈 줄 버림)
    - RPC `duplicateDatabaseRows {rowIds}` → `{"rowIds", "recordMap"}` (원본 `dbstruct.ts`): 문자열 ID 앞 100개, 없으면 400 `복제할 행을 고르세요.`. 첫 행이 행이 아니거나 볼 수 없거나 collection이 없으면 404 `행을 찾을 수 없습니다.`. 같은 collection의 살아 있고 볼 수 있는 요청 행만(없으면 같은 404). 하위 항목이 켜져 있으면 다른 요청 행 아래에 있는 행은 그 부모와 함께 복사되고, 볼 수 있는 모든 하위 항목도 복사해 복사본끼리 연결한다. 행 내용(중첩 블록, 하위 데이터베이스 블록은 제외)을 새 ID로 복사(20,000블록 넘으면 413 `너무 커서 복제할 수 없습니다.`). 값은 `writable_copy_values`, 맨 위 복사본 제목은 `"{제목 또는 제목 없음} (1)"`. 복사본은 원본 부모의 하위 항목 목록에서 원본 바로 뒤. `page_sort`가 있고 `can_edit_database_content`인 보기마다 복사본을 원본 바로 뒤에. 모두 `apply_as_user` 한 번. `rowIds`는 맨 위 복사본들
    - RPC `importCsvToCollection {collectionId, csv}` → `{"rows": int}` (원본 `database.ts`): 부모 블록 역할이 `read_and_write` 미만이면 403 `이 데이터베이스를 편집할 권한이 없습니다.`. 비면 `{"rows": 0}`. 10,001줄(머리글 포함)이나 200열 넘으면 413 `CSV가 너무 큽니다. 최대 10,000행, 200열까지 가져올 수 있습니다.`. 첫 열은 `title`, 이름이 같은 속성(대소문자 무시)이 있으면 그것, 없으면 새 `text` 속성(이름이 비면 `열 {i+1}`, ID는 기존과 겹치지 않는 4자 무작위). `checkbox`는 `yes|true|1|checked`면 `Yes` 아니면 `No`, `multi_select`는 쉼표로 나눠 다듬어 다시 이음. 새 행은 `created_time = now + 행 번호`. `apply_as_user` 한 번

- [ ] **Step 1: 실패하는 테스트 작성** — `test_database_rows.py`(데이터베이스는 u1의 개인 페이지 아래, 블록에 u2 `read_and_write`):
  - `test_duplicate_rows`: r1(본문에 텍스트 블록 하나)과 보기 `page_sort = [r1, r2]` → u2가 `[r1]` 복제 → `rowIds` 하나, 새 행 제목 `A (1)`, 새 행 `content`의 텍스트 블록이 새 ID이고 `copied_from == 원본 텍스트 블록`, 보기 `page_sort == [r1, 새 행, r2]`, 응답 `recordMap`에 새 행
  - `test_duplicate_rows_with_subitems`: 하위 항목 켜기, r1 아래 r2 → `[r1]` 복제 → 새 행 둘, 새 r1의 `kids`가 새 r2, 새 r2의 `par`가 새 r1. `[r1, r2]` 복제도 결과가 같다(r2는 r1과 함께 복사)
  - `test_duplicate_rows_leaves_hidden_values`: `pay` `{"default_access": "none"}`, u2가 r1 복제 → 복사본 저장 값에 `pay` 없음. u1이 복제하면 있음
  - `test_duplicate_rows_rules`: 빈 목록 → 400 `복제할 행을 고르세요.`, 다른 데이터베이스 행이 섞이면 그 행은 빠짐, 없는 ID → 404, u2가 `reader`면 403 `이 작업을 할 권한이 없습니다.`
  - `test_parse_csv`: `'a,"b,c"\r\n"x ""y""",z\n\n'` → `[["a", "b,c"], ['x "y"', "z"]]`
  - `test_import_csv(hooks)`: 스키마에 `done`(checkbox)·`tags`(multi_select). `"이름,Done,tags,메모,\n하나,yes,\" a , b \",첫,\n둘,no,,,끝\n"` → `{"rows": 2}`, 행 제목 `하나`·`둘`, `done` `[["Yes"]]`·`[["No"]]`, `tags` `[["a,b"]]`, 새 text 속성 `메모`와 `열 5`, 방송 origin `None`
  - `test_import_csv_too_large`: 10,001개 본문 줄 → 413, 201열 → 413, 저장된 행 없음
  - `test_import_csv_needs_edit`: u2 `reader` → 403 `이 데이터베이스를 편집할 권한이 없습니다.`
- [ ] **Step 2: 실패 확인** — `uv run --directory backend python -m pytest -q -p no:cacheprovider tests/test_database_rows.py` → FAIL
- [ ] **Step 3: 구현**
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 전체 백엔드 테스트 PASS
- [ ] **Step 5: 커밋** — 개발 로그 갱신, 승인 후 `git add backend/app/databases/common.py backend/app/databases/rows.py backend/app/main.py backend/tests/test_database_rows.py docs/agent_dev_log/YYYY-MM-DD.md` → `feat: 데이터베이스 행 복제와 CSV 가져오기`

### Task 9: 블록·데이터베이스 복제(트리 복사와 화면 복제의 행 채우기)

**Files:**
- Create: `backend/app/databases/copy.py`, `backend/app/databases/duplicate.py`
- Modify: `backend/app/records/apply.py` (저장 직전 단계에 `copy_marked_sources`), `backend/app/records/handlers.py` (`apply_changes`의 413 분기), `backend/app/databases/common.py` (`apply_as_user`의 413 분기), `backend/app/main.py`
- Test: `backend/tests/test_duplicate.py`

**Interfaces:**
- Consumes: Task 3 `redact_database_record`·`writable_copy_values`, Task 7 `owned_collections_of`, Task 8 `apply_as_user`·`record_map_of`, `pages.child_blocks`, `seed.space_view_of`, `store.get_record`·`children_of`·`new_id`
- Produces (원본 `dbcopy.ts`):
  - `copy.py`:
    - `MAX_COPY_BLOCKS = 20_000`, `class CopyTooLarge(Exception)`
    - `class TreeCopier` — `__init__(self, lookup: Lookup, user_id: str, space_id: str, *, rows: bool = True, max_blocks: int | None = None)`(상한은 부를 때 `max_blocks or MAX_COPY_BLOCKS`), 속성 `out: dict[str, tuple[str, dict]]`, `id_map: dict[str, str]`, `count: int`. `async def block(self, b: dict, parent_id: str, parent_table: str, extra: dict | None = None) -> str` — 원본 `TreeCopier.block`(공유를 끊었고 볼 수 없는 하위 페이지는 남김, `discussions`·`permissions`·`permissions_unlinked`·`archived_*`·페이지 검증 제거, 같은 데이터 소스로 복사하는 행은 `writable_copy_values`, 데이터베이스 블록이면 볼 수 있을 때만 가진 데이터 소스를 가린 스키마로 새로 만들고 보기도 새로). `async def collection_content(self, src: dict, dst: dict) -> None` — 템플릿은 항상, 행은 `rows`일 때, 볼 수 없는 행은 빼고 가린 값으로. `def finish(self) -> dict[str, tuple[str, dict]]` — JSON 안의 UUID(`"[0-9a-f]{8}-…-[0-9a-f]{12}"`)를 `id_map`으로 바꾸고(`copied_from`은 원래 값), collection 스키마는 `one_way_outside`, 보기 `page_sort`는 복사된 것만
    - `def one_way_outside(schema: dict | None, copied: set[str]) -> dict | None`
    - `async def copy_marked_sources(lookup: Lookup, user_id: str, changed: dict[str, "Change"]) -> None` — 원본 `onBeforePersist`: `nc_copy`가 붙은 collection마다 `nc_copy`를 지우고, 이번 호출에서 처음 만든 것이고 `copied_from` 원본이 살아 있으며 볼 수 있으면 `TreeCopier(rows = nc_copy == "with_content")`로 행·템플릿을 복사해 `changed`에 넣고, `template_pages`·새 보기의 `page_sort`를 복사본 ID로, 바깥 데이터베이스와의 양방향 관계는 한 방향으로. 상한을 넘으면 `TransactionError("This page is too large to duplicate", 413)`(handlers는 413을 `PayloadTooLargeError("너무 커서 복제할 수 없습니다.")`로 바꾼다 — `apply_changes`와 `apply_as_user`에 413 분기 추가)
  - `apply._apply_locked`: `team_sidebar_changes` 다음, `apply_row_defaults` 전에 `await copy_marked_sources(lookup, user_id, changed)`
  - `duplicate.py`(원본 응답 모양):
    - RPC `duplicateBlock {blockId, parentId, parentTable, afterId}` → `{"blockId"}` (원본 `handlers.ts`): 없거나 볼 수 없으면 404 `페이지를 찾을 수 없습니다.`. 부모 기본값은 원래 부모, `TreeCopier(rows=True)`(공간·팀 직속이면 원래 `permissions`를 유지), 넘치면 413 `너무 커서 복제할 수 없습니다.`. 부모가 `block`이면 `content` `listAfter`(`after = afterId 또는 blockId`), `team`이면 `team_pages`, `space`면 원본이 본인 `private_pages`에 있으면 거기, 아니면 space `pages`. `page`·`collection_view_page`는 제목 `"{제목} (1)"`. `apply_as_user` 한 번
    - RPC `duplicateDatabase {blockId, withContent}` → `{"blockId", "recordMap"}` (원본 `move.ts`): 없거나 죽었거나 볼 수 없으면 404 `데이터베이스를 찾을 수 없습니다.`, 데이터베이스 블록이 아니면 400 `데이터베이스가 아닙니다.`, 부모에 블록을 더할 수 없으면 403 `여기에는 페이지를 추가할 수 없습니다.`(블록 부모는 `read_and_write`, 팀은 통과, 공간은 멤버). `withContent is not False`면 행도. 복사본 데이터 소스 이름 `"{이름 또는 제목 없음} (1)"`, 원본 바로 뒤에 넣기는 `duplicateBlock`과 같음

- [ ] **Step 1: 실패하는 테스트 작성** — `test_duplicate.py`:
  - `test_duplicate_page`: u1이 팀 홈 아래 하위 페이지 P(본문 텍스트 둘, 토론 하나, 블록 `permissions`에 u2) 복제 → `blockId` 새 ID, 새 페이지 제목 `P (1)`, 팀 홈 `content`에서 P 바로 뒤, 본문 블록 새 ID 둘, 새 페이지에 `discussions`·`permissions` 없음
  - `test_duplicate_private_page`: u1 개인 페이지 복제 → u1 space_view `private_pages`에서 원본 바로 뒤
  - `test_duplicate_database_page`: 데이터베이스 페이지(행 둘, 행끼리 같은 데이터베이스 관계 `rel`, 보기 `page_sort`, 템플릿 하나, 바깥 데이터베이스 E와 양방향 관계 `ext`)를 `duplicateBlock` → 새 collection(`parent_id` = 새 블록), 새 보기의 블록·ID가 새것, 새 행 둘, 새 행의 `rel`이 새 행 ID를 가리킴, 새 `page_sort`가 새 행들, 새 collection `template_pages`가 새 템플릿, 새 스키마 `ext`에 `property` 키 없음(한 방향), E의 스키마는 그대로
  - `test_duplicate_template_into_collection`: 화면 `duplicateTemplate`처럼 `{"blockId": 템플릿, "parentId": collection, "parentTable": "collection"}` → 새 블록 `parent_table == "collection"`, `is_template` 그대로
  - `test_duplicate_database_rpc`: `withContent: False` → 새 데이터베이스에 행 없음·템플릿 있음, 데이터 소스 이름 `업무 (1)`, 원본 바로 뒤. `withContent` 없음 → 행 있음. 텍스트 블록 → 400 `데이터베이스가 아닙니다.`, 볼 수 없는 블록 → 404. u2가 읽기만 할 수 있는 페이지 안의 데이터베이스 → 403
  - `test_copy_leaves_hidden_values_and_rows`: 데이터베이스에 `pay` `{"default_access": "none"}`, 행 단위 규칙 없이 u2 `read_and_write`, 그리고 `permissions_unlinked`로 u2에게서 막은 행 → u2가 부모 페이지를 복제하면 새 스키마에 `pay` 없음, 새 행에 `pay` 값 없음, 막은 행은 복사 안 됨
  - `test_client_duplicate_fills_rows`: 화면 `duplicate.ts`처럼 u1이 `applyChanges` 한 호출로 새 블록, `copied_from = 원본 collection`·`nc_copy: "with_content"`인 새 collection, 새 보기(`page_sort` = 원본 행 ID들)를 만듦 → 저장된 새 collection에 `nc_copy` 없음, 새 collection 아래 행 둘, 새 보기 `page_sort`가 새 행 ID들. `nc_copy: "without_content"`면 템플릿만
  - `test_duplicate_too_large(monkeypatch)`: `copy_module.MAX_COPY_BLOCKS = 3`, 블록 다섯 개 페이지 → 413 `너무 커서 복제할 수 없습니다.`, 새 블록이 저장되지 않음(`current_lsn` 그대로)
  - `test_duplicate_broadcasts_without_origin(hooks)`: `duplicateBlock` 뒤 잡힌 방송의 origin이 `None`
- [ ] **Step 2: 실패 확인** — `uv run --directory backend python -m pytest -q -p no:cacheprovider tests/test_duplicate.py` → FAIL
- [ ] **Step 3: 구현**
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 전체 백엔드 테스트 PASS
- [ ] **Step 5: 커밋** — 개발 로그 갱신, 승인 후 `git add backend/app/databases/copy.py backend/app/databases/duplicate.py backend/app/records/apply.py backend/app/records/handlers.py backend/app/databases/common.py backend/app/main.py backend/tests/test_duplicate.py docs/agent_dev_log/YYYY-MM-DD.md` → `feat: 블록·데이터베이스 복제`

### Task 10: 데이터베이스 템플릿 적용

**Files:**
- Create: `backend/app/databases/templates.py`
- Modify: `backend/app/main.py`
- Test: `backend/tests/test_database_templates.py`

**Interfaces:**
- Consumes: Task 8 `apply_as_user`·`record_map_of`, `pages.child_blocks`, `richtext.to_plain_text`, `store.children_of`·`new_id`, `effective_role`
- Produces (원본 `automation/templateVars.ts`, `automations/templates.ts`, `database.ts`):
  - `TEMPLATE_ME = "template-variable:me"`, `DEFAULT_TIME_ZONE = "Asia/Seoul"`, `MAX_TEMPLATE_OPS = 20_000`, `class TemplateTooLarge(Exception)`
  - `def template_date(kind: str, now_ms: int, time_zone: str | None) -> dict` — `today` → `{"type": "date", "start_date": "YYYY-MM-DD"}`, `now` → `{"type": "datetime", "start_date", "start_time": "HH:mm", "time_zone": <쓴 시간대 이름>}`. 시간대가 없거나 `ZoneInfo`가 열지 못하면 `DEFAULT_TIME_ZONE`
  - `def instantiate_rich_text(rt: Any, *, now_ms: int, time_zone: str | None, user_id: str) -> Any` — `["d", {..., "template_variable": "today"|"now"}]`는 구체 날짜로(작성자가 고른 `date_format`·`time_format`·`reminder`는 유지), `["u", TEMPLATE_ME]`는 `["u", user_id]`. 바꿀 것이 없으면 받은 값 그대로
  - `def instantiate_properties(props: dict | None, **vars) -> dict`
  - `async def template_of_row(lookup, row: dict, tpl_id: str, user_id: str) -> dict | None` — 살아 있고, (같은 collection의 `is_template` 행이거나 그 collection `template_pages`에 있고) 볼 수 있을 때만
  - `async def template_ops(lookup, row: dict, tpl: dict, user_id: str, *, override: bool = False, now_ms: int | None = None) -> list[dict]` — 원본 `templateOps`: 템플릿 값으로 빈 속성 채우기(`override`면 템플릿 값이 비어 있지 않을 때 덮기), 본문 하위 트리 복사(하위 페이지와 본문, 템플릿이 가진 인라인 데이터베이스는 새 데이터 소스와 행까지, 보기는 새로 만들고 템플릿 ID·복사된 ID를 새 ID로 바꿔 필터가 새 페이지를 가리키게), 아이콘·표지·전체 너비·작은 글씨·글꼴(`override`가 아니면 행에 이미 있는 값 유지), 마지막에 `last_edited_*`와 `copied_from = 템플릿`. 연산이 `MAX_TEMPLATE_OPS`를 넘으면 `TemplateTooLarge`. 시간대는 `user_settings.settings.time_zone`
  - RPC `applyDatabaseTemplate {rowId, templateId, override}` → `{"blockId", "recordMap"}`: 행이 없거나 죽었으면 404 `페이지를 찾을 수 없습니다.`, 행 역할이 `read_and_write` 미만이면 403 `이 페이지를 편집할 권한이 없습니다.`, `template_of_row`가 없으면 404 `템플릿을 찾을 수 없습니다.`, 넘치면 413 `템플릿이 너무 커서 적용할 수 없습니다.`. `apply_as_user` 한 번

- [ ] **Step 1: 실패하는 테스트 작성** — `test_database_templates.py`:
  - `test_template_dates`: `template_date("today", 1764532800000, "Asia/Seoul") == {"type": "date", "start_date": "2025-12-01"}`, `template_date("now", 1764532800000, "Asia/Seoul") == {"type": "datetime", "start_date": "2025-12-01", "start_time": "05:00", "time_zone": "Asia/Seoul"}`, `template_date("today", 1764532800000, "UTC")["start_date"] == "2025-11-30"`, 시간대 `"없는/시간대"` → `Asia/Seoul`과 같음
  - `test_instantiate_rich_text`: `[["‣", [["d", {"type": "date", "start_date": "2000-01-01", "template_variable": "today", "date_format": "relative"}]]], [" "], ["‣", [["u", "template-variable:me"]]]]` → `[["‣", [["d", {"type": "date", "start_date": "2025-12-01", "date_format": "relative"}]]], [" "], ["‣", [["u", "u9"]]]]`(`now_ms=1764532800000`, `Asia/Seoul`, `user_id="u9"`). 변수가 없는 값은 같은 객체
  - `test_apply_database_template`: 데이터베이스(스키마 `status` select, `asg` person, `due` date)에 템플릿 T(`status` `[["진행"]]`, `asg` 나 변수, `due` 오늘 변수, 아이콘 `📌`, 본문 텍스트 하나와 하위 페이지 하나(본문 텍스트 하나)), 행 R(`status` 비어 있음, 제목 `회의`) → u2(`read_and_write`)가 `{"rowId": R, "templateId": T}` → 200 `{"blockId": R, "recordMap"}`. 저장된 R: 제목 `회의` 그대로, `status` `[["진행"]]`, `asg`에 u2, `due`의 `start_date`가 오늘(Asia/Seoul), `format.page_icon == "📌"`, `content`에 새 블록 둘(하위 페이지의 본문도 새 ID), `copied_from == T`
  - `test_template_keeps_existing_values_unless_override`: R `status` `[["완료"]]` → 적용 뒤 그대로, `override: True` → `[["진행"]]`
  - `test_template_inline_database_and_filter`: T 본문에 T 자신의 인라인 데이터베이스(행 하나)와, 원본 데이터베이스를 가리키는 연결 보기(필터 값에 T의 ID) → 적용 뒤 R 아래 새 데이터베이스 블록과 새 collection·새 행, 연결 보기의 새 레코드 필터 값이 R의 ID
  - `test_template_rules`: 템플릿이 아닌 다른 행 ID → 404 `템플릿을 찾을 수 없습니다.`, 다른 데이터베이스의 템플릿 → 404, 없는 행 → 404 `페이지를 찾을 수 없습니다.`, u2 `reader` → 403 `이 페이지를 편집할 권한이 없습니다.`, 비로그인 → 401
- [ ] **Step 2: 실패 확인** — `uv run --directory backend python -m pytest -q -p no:cacheprovider tests/test_database_templates.py` → FAIL
- [ ] **Step 3: 구현**
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 전체 백엔드 테스트 PASS. 화면 테스트 `pnpm --dir frontend/apps/web test`와 `pnpm --dir frontend/apps/web typecheck`도 PASS(화면 코드는 바꾸지 않았음을 확인)
- [ ] **Step 5: 커밋** — 개발 로그 갱신, 승인 후 `git add backend/app/databases/templates.py backend/app/main.py backend/tests/test_database_templates.py docs/agent_dev_log/YYYY-MM-DD.md` → `feat: 데이터베이스 템플릿 적용`

### Task 11: 브라우저로 두 계정 확인과 기록

**Files:**
- Modify: `docs/agent_dev_log/<작업한 날짜>.md`
- (확인 중 문제가 나오면 해당 Task로 돌아가 테스트부터 추가해 고친다)

진행자가 직접 한다. 개발 DB를 `0004`까지 올리고(`uv run --directory backend python -m alembic upgrade head`), 백엔드를 다시 켠 뒤 `.claude/launch.json`의 `api`·`web`으로 띄워 `localhost:5173`에서 본다(3001은 빌드본이라 `pnpm build` 전에는 바뀐 화면이 없다). 쿠키를 나누려고 관리자 `admin@example.com`은 `localhost:5173`, 홍길동 `hong@example.com`은 `127.0.0.1:5173`을 쓴다. 비밀번호는 `backend/.env`의 `SAMPLE_USER_PASSWORD`. 홍길동은 관리자 워크스페이스 멤버다(11-30 로그). 화면 문구는 대부분 영어다(바꾸지 않음).

- [ ] **Step 1: 만들기와 보기**
  - [ ] 관리자: 팀 홈에서 `/` 메뉴로 인라인 데이터베이스와 전체 페이지 데이터베이스를 만들고, 행 셋·속성(텍스트, 숫자, 선택, 다중 선택, 날짜, 사람, 체크박스, 수식, 고유 ID)을 추가한다. 새로고침 뒤에도 남는다
  - [ ] 고유 ID가 1, 2, 3으로 붙고, 행을 지우고 새로 만들면 4가 된다. 주소창 끝을 `/<접두어>-2`로 바꾸면 2번 행이 열린다
  - [ ] 보드·목록·캘린더·갤러리·타임라인 보기를 추가하고, 필터·정렬·그룹·계산(합계 등)을 바꾼 뒤 새로고침해도 유지된다
- [ ] **Step 2: 두 사람 동시 편집(실시간)**
  - [ ] 두 창이 같은 데이터베이스를 연 상태에서 관리자가 행을 추가·제목 수정하면 홍길동 창에 1초 안에 보이고, 반대도 된다
  - [ ] 홍길동이 속성을 추가하거나 보기 필터를 바꾸면 관리자 창에 1초 안에 반영된다
  - [ ] 두 사람이 서로 다른 행의 같은 속성을 동시에 바꿔도 둘 다 남는다. 같은 셀을 동시에 바꾸면 한쪽 값으로 맞춰지고 두 창이 같다
  - [ ] 고유 ID 데이터베이스에 두 사람이 거의 동시에 행을 추가해도 번호가 겹치지 않는다
- [ ] **Step 3: 관계·롤업·수식·하위 항목·템플릿**
  - [ ] 두 데이터베이스 사이 양방향 관계를 만들고 행을 연결하면 반대편 행에도 보이고, 롤업(개수·합계)과 그 롤업을 쓰는 수식이 맞게 계산된다. 상대 데이터베이스가 다른 페이지에 있어도 관계 선택기에 행이 나온다(`loadCollectionRows`)
  - [ ] 하위 항목을 켜고 행을 자기 아래로 넣으려 하면 되돌려진다(저장 거절 안내)
  - [ ] 템플릿을 만들어(사람 "나", 날짜 "오늘" 변수 포함) 새 행에 적용하면 값·아이콘·본문이 채워지고, 홍길동이 적용하면 "나"가 홍길동이다
  - [ ] 템플릿 메뉴의 "복제"가 되고 목록에 바로 보인다
- [ ] **Step 4: 연결 데이터베이스·복제·CSV**
  - [ ] 다른 페이지에서 "연결된 데이터베이스"로 원본을 고르면(데이터 소스 검색) 같은 행이 보이고, 연결 보기에서 고친 값이 원본에 반영된다
  - [ ] 행 여러 개 복제, 데이터베이스 블록 ⋮⋮ › "Make a copy with content/empty copy", 페이지 메뉴 "Duplicate with/without page content", 일반 페이지 복제가 된다. 복사본의 관계·보기 순서가 복사본끼리 이어진다
  - [ ] 새 데이터베이스 패널과 데이터 소스 관리의 CSV 가져오기가 되고, 가져온 행이 요청한 창에 바로 보인다
- [ ] **Step 5: 권한(데이터베이스를 관리자 개인 페이지에 두고 홍길동에게 공유 — 공유 메뉴가 아직 열리지 않으면 개발자 도구나 `set_fields`와 같은 방법으로 권한을 넣는다)**
  - [ ] 관리자가 데이터베이스를 잠그면 홍길동 화면에서 보기·속성을 바꿀 수 없고 행은 추가·편집된다. 잠금 해제 뒤 다시 된다
  - [ ] 속성 권한에서 "급여" 속성을 "접근 없음"으로 하면 홍길동 화면에서 그 열과 값이 사라지고(새로고침 전에도), 다시 "데이터베이스 접근 따르기"로 하면 돌아온다
  - [ ] 행 단위 접근 규칙(사람 속성 → 편집 가능)을 켜면, 데이터베이스 공유가 없는 홍길동이 자기 이름이 들어간 행만 열 수 있다. 규칙을 끄면 열 수 없다
  - [ ] 홈 › 내 작업(작업 데이터베이스로 바꾸기 뒤)에 홍길동 담당 행이 마감일 순으로 나온다
- [ ] **Step 6: 결과 기록** — 개발 로그에 확인 결과(되는 것, 안 되는 것, 미검증), 화면에서 본 오류·영어 문구, 남은 일(아래 "다른 계획으로 넘긴 것")을 적는다
- [ ] **Step 7: 커밋** — 승인 후 `git add docs/agent_dev_log/YYYY-MM-DD.md` → `docs: 데이터베이스 서버 기능 확인 결과 기록`

---

## 다른 계획으로 넘긴 것

- **자동화(계획 미정, 원본 순서상 뒤):** `getAutomations`(실제), `saveAutomation`, `setAutomationStatus`, `deleteAutomation`, `duplicateAutomation`, `getAutomationRuns`, `runButtonServerSteps`, `setTemplateRecurrence`(반복 템플릿 — 템플릿 메뉴의 "Repeat"는 지금 `알 수 없는 요청입니다.`), 스프린트 완료 `completeSprint`와 자동 스프린트 작업(`sprints.tick`), 그 쓰기 검사(`sprintSettingsProblem`, 복사본의 `automated_by` 지우기), 자동화 레코드 가리기(`automationForViewer`).
- **양식(계획 미정):** `getPublicForm`, `emailFormResponse`, 공개 양식 정책(`form_config.permission`), `canWriteNewRow`.
- **가져오기·내보내기:** `previewCsv`·`mergeCsv`(업로드 필요), `exportCollectionViewCsv`(화면이 부르지 않음 — 화면이 직접 내보냄), 다른 워크스페이스로 복제(`duplicateToSpace`, `getMoveTargets`)와 그 정책(`copyPolicyProblem`).
- **기록·휴지통:** `getFeedViews` 실제(페이지 조회 기록 `page_views`와 `recordPageView`), 버전 복원의 데이터베이스 복원(`restoreVersion`).
- **공유:** 데이터베이스 공유 역할("내용 편집", "만들기 가능")과 행 단위 규칙을 고르는 공유 메뉴 화면 확인(이번에는 서버 규칙만), 그룹 공유(`group_permission`)가 데이터베이스·행 역할에 반영되는 것(속성 권한의 그룹 예외는 이번에 포함).
- **템플릿 갤러리(계획 미정, 사용자 판단 필요):** `listTemplates`, `getTemplatePreview`, `getTemplate`(실제), `applyTemplateToDatabase`(새 데이터베이스 패널 "More templates"), `getTemplateReviews`, `reviewTemplate`, `getAddedTemplates`. 원본 갤러리 내용(`content/catalog.ts`)을 들일지 정해야 한다.
- **배포:** 요청 횟수 제한(복제 시간당 50,000블록 등), 행 접근 결과 60초 캐시.
- **하지 않음:** 서버 쿼리 엔진(`queryRows` — 화면이 부르지 않음. 서버 계산이 필요해지면 그때 `runQuery`·수식 엔진 포팅을 따로 계획), AI(`aiFormula`, `aiFormulaFeedback`, `aiAutofill`, `aiTableToDatabase` — 0.1 결정대로 숨김).
- **검색:** 빠른 찾기 필터(`searchFilters.ts`, 데이터베이스 이름으로 찾기 포함).
