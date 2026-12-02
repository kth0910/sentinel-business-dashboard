# 가져오기·내보내기 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

> **진행자 메모(2026-12-02):** 병렬 에이전트 `import-export`가 워크트리에서 만든다(임시 PostgreSQL 55443). 공유·기록·휴지통·템플릿·계정 작업과 같은 시각에 진행되므로 공용 파일(`main.py`, `databases/rows.py`, `files/*`)은 최소로 고친다. **새 Alembic 마이그레이션은 없다**(기존 `scheduled_jobs`·`files` 표로 충분).

**Goal:** 화면이 부르지만 서버에 없는 가져오기·내보내기·다른 워크스페이스로 복제 RPC를 만든다. 노션식 가져오기(Markdown·텍스트·HTML·CSV·TSV·ZIP)로 페이지·데이터베이스를 만들고, CSV를 기존 데이터베이스에 합치며, 페이지·워크스페이스를 Markdown & CSV / HTML ZIP으로 내보내고, 페이지를 다른 워크스페이스로 복제한다.

**Architecture:** 새 패키지 `backend/app/transfer/`. (1) **가져오기**: 올린 파일(`/api/upload`로 이미 저장됨, 올린 사람만 읽음 — `read_stored_file`)을 읽어 형식별 해석기(`markdown.py`·`htmlin.py`·`table.py`·`zipin.py`)가 선언형 블록 명세(spec, 원본 `content/spec.ts`)를 만들고, `spec.OpsBuilder`가 `set` 연산으로 바꿔 `apply_as_user` 한 번으로 쓴다(guard·새 파일 참조 검사 그대로). ZIP 안 이미지는 `store_bytes`로 올린 사람 소유 파일이 된다. 해석은 이벤트 루프 밖 스레드에서, 동시에 `MAX_HEAVY`개까지. (2) **내보내기**: 비동기 단계에서 `pages.page_chunk`를 페이지마다 불러 **그 사람이 지금 여는 페이지와 똑같이 가린 레코드 맵**(읽을 수 없는 하위 페이지·행은 빠지고, 볼 수 없는 속성 값과 "접근 없음" 속성은 지워짐)을 모으고, 동기 단계(스레드)에서 그 맵만 보고 Markdown/HTML/CSV를 그려 디스크의 임시 ZIP에 쓴 뒤 `store_stream(private=True)`로 저장한다(만든 사람만 받음). 7일 뒤 `scheduled_jobs`의 `export_expire` 작업이 파일을 지운다. (3) **다른 워크스페이스로 복제**: 기존 `databases.copy.TreeCopier`로 대상 공간에 복사본을 만들고 `apply_as_user`로 쓴다.

**Tech Stack:** Python 3.15(표준 `zipfile`·`zlib`·`html.parser`·`csv` 없이 기존 `parse_csv`), FastAPI, SQLAlchemy async, PostgreSQL 17. 새 패키지 없음. 화면 수정 없음.

**Spec:** `docs/superpowers/specs/2026-11-25-daily-report-dashboard-design.md` 0장(업무관리시스템 엑셀 가져오기는 보류 — 이 계획 범위 아님), 0.2 계획 순서의 "가져오기·내보내기".

**범위:** 원본 `api/modules/import.ts`(`importFiles`·`previewCsv`·`mergeCsv`), `export.ts`(`startPageExport`·`exportWorkspace`), `move.ts`(`getMoveTargets`·`duplicateToSpace`; `duplicateDatabase`는 이미 있음), `content/spec.ts`·`csv.ts`·`markdown.ts`·`html.ts`·`zip.ts`·`render.ts`의 필요한 부분.

## 이번 계획의 결정 [제안]

- **`getJobStatus`는 만들지 않는다.** 원본 서버에 없고(화면 `exportPage.ts`가 노션 API 모양의 `taskId` 응답을 대비해 둔 코드뿐), 이 서버의 `startPageExport`는 `taskId`를 돌려주지 않으므로 화면이 부르지 않는다.
- **PDF 페이지 내보내기는 서버가 501을 돌려 화면의 기존 내보내기(`exportLocally`, 브라우저 인쇄)가 하게 한다(원본과 다름).** 원본은 인쇄용 HTML을 서버가 만들어 `render` 파일로 그 자리에서 열게 한다. 화면이 이미 같은 일을 하고(404·501이면 화면 내보내기로 넘어감), 서버가 만든 HTML을 같은 출처에서 그 자리에 여는 길을 새로 열지 않는다. 워크스페이스 PDF 내보내기는 원본대로 Business 요금제 이상만이라 지금(`plus`) 403.
- **서버 내보내기와 화면 내보내기의 역할:** 화면 `exportPage`는 서버를 먼저 부르고 404·501일 때만 스스로 내보낸다. 서버가 Markdown·HTML을 맡으면 화면 내보내기는 PDF 전용이 된다(겹치지 않음). 서버 쪽은 하위 페이지 전체(화면은 깊이 6·200쪽 상한), 첨부 파일 포함, 데이터베이스 전체 행을 CSV로 내보낸다.
- **데이터베이스 CSV는 저장된 값만 글자로 바꾼다(원본과 다름).** 원본은 공용 질의 엔진(`runQuery`·`formatPropertyValue`)으로 "현재 보기"의 필터·정렬과 수식·롤업 값까지 계산한다. 이 서버에는 그 엔진이 없어 (a) 행은 읽을 수 있는 모든 행을 보기의 직접 정렬 순서로, (b) 열은 "현재 보기"면 그 보기에 보이는 속성, "모든 보기"면 모든 속성, (c) 수식·롤업·고유 ID·버튼 값은 비운다. 읽을 수 없는 행이나 볼 수 없는 속성 값은 이미 가린 레코드 맵에서 그리므로 새지 않는다.
- **댓글 내보내기(HTML)는 페이지·블록 댓글만, 속성 값 댓글은 넣지 않는다.** 속성 값 댓글은 속성 권한에 따라 보여야 해서 단순하게 뺀다.
- **가져오는 형식은 Markdown(.md .markdown)·텍스트(.txt)·HTML(.html .htm)·CSV·TSV·ZIP(이 형식들과 이미지)만(원본보다 적음).** Word(.docx)·PDF·Excel(.xlsx)·OPML·Evernote(.enex)·Trello(.json)는 400 `이 형식은 아직 가져올 수 없습니다. Markdown, 텍스트, HTML, CSV, TSV, ZIP 파일을 올려 주세요.` 이유: PDF는 해석기가 표준 라이브러리에 없고, docx·xlsx는 XML 해석을 새로 들여야 해 이번 범위를 넘는다(사용자 확인).
- **가져온 문서의 외부 이미지 주소는 서버가 가져오지 않는다.** `https://…` 이미지는 주소 그대로 이미지 블록이 된다(원본과 같음). 그래서 `safefetch` 호출이 없다. `javascript:` 등 http(s)·mailto가 아닌 링크와 `/files/`가 아닌 상대 주소는 버린다.
- **상한(원본 + 이 서버에 맞춤):** 요청당 파일 20개, 파일 하나 50MB(업로드 상한과 같음), ZIP 풀기 합계 256MB·항목 5,000개(중첩 ZIP 한 단계까지, 머리의 크기를 믿지 않고 풀며 셈), 경로에 `..`·절대 경로·드라이브 문자가 있는 항목은 버림, 만들 블록 20,000개, CSV 10,000행·200열(병합도 같음), 목록·인용·HTML 중첩 깊이 20단계(넘으면 평평하게), 가져오기 사람마다 12시간 120파일, 내보내기 사람마다 1분 30번, 무거운 처리(해석·그리기·압축) 동시 2개(빈 자리를 10초 기다리다 없으면 429 `다른 가져오기·내보내기가 진행 중입니다. 잠시 뒤에 다시 시도해 주세요.`), 내보내기 레코드 100,000개·첨부 합계 1GB(넘으면 413).
- **내보내기 결과는 만든 사람만 받는다(`private` 파일, 기존 규칙).** 7일 뒤 `export_expire` 예약 작업이 `files` 줄과 디스크 파일을 지운다. 워크스페이스 내보내기는 원본처럼 받은 편지함에도 `export_completed` 알림(내려받기 단추, 7일)을 넣는다. 페이지 내보내기의 "크면 받은 편지함으로 미루기"(`deferred`)는 하지 않는다(요청 안에서 끝냄, 상한으로 막음).
- **내보내기 정책:** `space.disable_export`(팀 `settings.disable_export`가 `False`면 예외), 팀 `settings.disable_export`가 참이면 금지. 관리자(소유자·멤버 관리자)는 예외. 게스트는 그 페이지 전체 권한(`editor`)이 있어야 한다. 모두 원본 `policy.ts`대로.
- **다른 워크스페이스로 복제:** 원본대로 원본 페이지 전체 권한, 대상 워크스페이스 멤버, 원본 공간 `settings.disable_move_to_space`면 거절, 한 번에 50개, 블록 20,000개, 사용자별 복사 예산(`spend_copy_budget`, 원본의 시간당 50,000)과 같은 예산을 쓴다. 복사본은 대상 공간 ID를 가진다(파일 주소·멘션·관계는 그대로라 원본 공간 것을 가리킬 수 있음 — 원본 경고 문구 그대로).
- **오류 문구는 한국어, 응답 키는 원본 그대로.** 요청 횟수 제한·동시 처리 제한은 메모리(워커 1개 전제, 재시작하면 초기화). 감사 기록은 옮기지 않는다.

## Global Constraints

- 화면 문구·서버 오류 메시지는 한국어. 제품 이름 `CoolNotion!`, 제목 없는 페이지 `제목 없음`(가져온 파일 이름이 비면 이 이름).
- 새 Python 패키지 없음. 테스트는 `uv run --directory backend python -m pytest -q -p no:cacheprovider`(이 워크트리는 임시 DB 55443을 환경 변수로).
- 레코드 쓰기는 `apply_as_user`(가져오기·병합·복제), 알림은 `ServerWrite`. `put_record`·`seed.save` 직접 호출 금지. 레코드 맵은 `RecordMapBuilder`(`record_map_of`).
- `files` 표에 쓰는 곳은 `app.files` 패키지뿐(만료 삭제 함수는 `app/files/store.py`에 둔다). `store_stream`은 성공 때 commit, 실패 때 rollback으로 세션 전체를 끝낸다 → 레코드 쓰기 전에 부르고, 부른 뒤에는 다시 읽는다.
- 무거운 CPU 일(해석·그리기·압축)은 `transfer.limits.run_heavy`(스레드, 동시 2개)로만. 스레드 안에서는 DB를 열지 않는다.
- 권한은 서버가 확인한다. 같은 워크스페이스 멤버가 아닌 사람의 이메일을 보내지 않는다(레코드 맵은 `RecordMapBuilder`가 가림).

## Review Focus

- **내보내기로 새는 것:** 읽을 수 없는 하위 페이지·행·멘션 대상 제목, 볼 수 없는 속성 값·"접근 없음" 속성 이름, 읽을 수 없는 파일이 결과에 들어가면 안 된다 → `test_export_hides_unreadable`, `test_export_redacts_properties`, `test_export_files_only_readable`.
- **내보내기 결과를 남이 받기:** 결과 파일은 만든 사람만 → `test_export_file_private`.
- **가져오기로 권한 얻기:** 읽을 수 없는 페이지 아래로 가져오기, 남이 올린 파일 가져오기, 읽을 수 없는 `/files/` 주소를 문서에 넣어 참조 만들기 → `test_import_rules`, `test_import_foreign_upload`, `test_import_unreadable_file_link`.
- **ZIP·CSV 폭탄과 경로 조작** → `test_zip_bomb`, `test_zip_slip`, `test_csv_limits`, `test_deep_nesting`.
- **다른 워크스페이스로 복제:** 전체 권한 없는 페이지, 멤버가 아닌 대상, 막힌 공간, 볼 수 없는 하위 페이지·속성 값 → `test_duplicate_to_space_rules`, `test_duplicate_to_space_hides`.
- **이벤트 루프 막기:** 해석·압축은 스레드, 동시 2개 → `test_heavy_slots`.

---

### Task 1: 공통 기반 — 무거운 일 자리, 요청 횟수, ZIP, 표(CSV), spec → 연산

**Files:**
- Create: `backend/app/transfer/__init__.py`, `limits.py`, `ziputil.py`, `table.py`, `spec.py`
- Modify: `backend/app/databases/rows.py` (`parse_csv`에 `delimiter` 인자 하나만 더함, 기본 `,`)
- Test: `backend/tests/test_transfer_basics.py`

**Interfaces (Produces):**
- `limits.run_heavy(fn, *args)` — 동시 `MAX_HEAVY=2`, 자리를 `WAIT_SECONDS=10` 기다리다 없으면 `RateLimitedError(BUSY)`, `asyncio.to_thread`. `limits.hit(key, limit, window_ms) -> bool`(메모리 슬라이딩 창).
- `ziputil.read_zip(data, budget) -> list[ZipEntry(name, data)]` — 이름 정리(`\`→`/`, 빈·`.`·`..`·절대·드라이브 항목 버림), 숨김 파일·`__MACOSX` 버림, 항목 수·풀린 합계를 실제로 풀며 셈(`ZipBudget`), 넘으면 `ZipError`. `ziputil.safe_entry_name(path)`.
- `table.parse_table(text, kind) -> list[list[str]]` — BOM 제거, CSV는 첫 줄로 구분자(`,`·`;`·탭) 추정, TSV는 탭, `rows.parse_csv` 재사용(상한 10,001줄·200열 → `TableTooLarge`). `parse_date_cell`, `infer_column_type`, `CSV_COLUMN_TYPES`, `rows_to_db(name, rows, types) -> DbSpec dict`, `to_csv(rows) -> str`(BOM, CRLF).
- `spec.OpsBuilder(space_id, user_id)` — 원본 `OpsBuilder`: `block(spec, parent_id, parent_table, extra) -> id`, `database(db, block_id)`, `ops`, `block_count`. `encode_row_value(prop, v)`, `build_property(p)`, `default_status_schema()`, `short_prop_id()`.

- [ ] Step 1: 실패하는 테스트 — 구분자 추정·BOM, 형 추정(체크박스·숫자·날짜·URL·이메일·선택), `rows_to_db`(첫 열 제목, `skip`), `to_csv` 왕복, ZIP 정상·`../` 항목 버림·풀린 합계 초과·항목 수 초과·머리 크기를 속인 항목, `OpsBuilder`(문단·할 일·코드·표·데이터베이스와 행 값 인코딩), `run_heavy` 동시 2개(세 번째는 기다림, 10초 넘으면 429 — 기다림 시간은 테스트에서 줄임)
- [ ] Step 2~4: 실패 확인 → 구현 → 통과
- [ ] Step 5: 커밋 `feat: 가져오기·내보내기 공통 기반(ZIP·표·블록 명세)`

### Task 2: 다른 워크스페이스로 복제 — `getMoveTargets`, `duplicateToSpace`

**Files:** Create `backend/app/transfer/move.py`; Modify `backend/app/main.py`(import 한 줄); Test `backend/tests/test_move_to_space.py`

**Interfaces:**
- `getMoveTargets {spaceId}` → `{spaceId, teamIds, recordMap}` (멤버 아니면 403 `이 워크스페이스의 멤버가 아닙니다.`). 참여한 팀 중 살아 있고 보관되지 않은 것.
- `duplicateToSpace {blockIds, spaceId, parent}` → `{blockIds, spaceId, domain, recordMap}`. 규칙: 대상 멤버(403), 50개, 원본 살아 있고 읽을 수 있음(404), 같은 공간이면 400, 전체 권한 필요(403 `옮기려면 이 페이지의 전체 권한이 필요합니다.`), `page`·`collection_view_page`만(400), 원본 공간 `settings.disable_move_to_space`(403). 부모: `private`(내 space_view `private_pages` 맨 앞, 페이지 권한 본인 `editor`), `team`(그 공간의 살아 있는 팀, 열린 팀이 아니면 멤버여야), `page`(그 공간의 살아 있는 페이지, `read_and_write` 이상). 복사는 `TreeCopier(lookup, uid, target_space, rows=True, max_blocks=20000)`, 예산 `spend_copy_budget`, 쓰기 `apply_as_user`.

- [ ] Step 1: 테스트 `test_move_targets`, `test_duplicate_to_space`(개인·팀·페이지 아래, 하위 페이지·데이터베이스 행 복사, 새 공간 ID), `test_duplicate_to_space_rules`(멤버 아님·같은 공간·편집 권한만·막힌 공간·없는 팀·남의 페이지 부모), `test_duplicate_to_space_hides`(공유를 끊은 하위 페이지·볼 수 없는 속성 값은 복사되지 않음)
- [ ] Step 2~4
- [ ] Step 5: 커밋 `feat: 페이지를 다른 워크스페이스로 복제`

### Task 3: 가져오기 해석기 — Markdown, HTML, ZIP 배치

**Files:** Create `backend/app/transfer/markdown.py`, `htmlin.py`, `zipin.py`, `inline.py`(인라인 서식 → 리치 텍스트); Test `backend/tests/test_transfer_parsers.py`

**Interfaces:**
- `markdown.parse_markdown(text, ctx) -> (title | None, blocks)` — 제목(`#`~`####`, 첫 `# 제목`은 페이지 제목), 문단, 글머리·번호·할 일 목록(들여쓰기 중첩, 깊이 20), 인용, 코드 펜스(언어), 구분선, 이미지 `![](src)`, 표(파이프), `$$` 수식, `<aside>` 콜아웃, 인라인 굵게·기울임·코드·취소선·링크·`<u>`.
- `htmlin.parse_html(text, ctx) -> (title | None, blocks)` — `html.parser` 기반. `h1`~`h4`, `p`, `ul/ol/li`(체크박스 → 할 일), `blockquote`, `pre`, `hr`, `img`, `table`, `details/summary`(토글), `figure.callout`, 인라인 `b/strong/i/em/code/s/del/u/a/br`. `<script>`·`<style>`·`<head>` 무시. 제목은 `h1.page-title` > `<title>`.
- `ctx`: `resolve_image(src) -> url | None`, `resolve_link(href) -> url | None`, `resolve_page_link(href) -> spec | None`.
- `zipin.zip_specs(entries, store_image) -> list[spec]` — 원본 `zipSpecs`(맨 위 공통 폴더 떼기, `제목 <32자리 ID>.md` + 같은 이름 폴더 = 하위 페이지, `.csv` + `_all.csv` 우선, 행 페이지 내용 붙이기, 남는 폴더는 폴더 페이지). 이미지는 `store_image(path, bytes) -> url`(비동기 쪽이 나중에 저장하도록 자리표시 주소를 주고 목록을 돌려줌).

- [ ] Step 1: 테스트 — 각 블록 종류, 깊은 중첩 평평하게, `javascript:` 링크 버림, HTML 스크립트 무시, 30만 자 악성 입력이 1초 안에 끝남, ZIP 배치(하위 페이지·데이터베이스·이미지·링크)
- [ ] Step 2~4
- [ ] Step 5: 커밋 `feat: Markdown·HTML·ZIP 가져오기 해석기`

### Task 4: 가져오기 RPC — `importFiles`, `previewCsv`, `mergeCsv`

**Files:** Create `backend/app/transfer/imports.py`; Modify `backend/app/main.py`; Test `backend/tests/test_import.py`

**Interfaces:**
- `importFiles {spaceId, parent, files:[{name,url}], csvTypes?}` → `{pageIds, pages, databases, recordMap}`. 멤버(403), 파일 1~20개, 파일은 **올린 사람 본인 것만**(`read_stored_file`, 아니면 404 `올린 파일을 찾을 수 없습니다: 이름`), 부모 `page`는 같은 공간·`read_and_write`(403), `afterBlockId`는 그 페이지 `content`에 있을 때만. 해석은 `run_heavy`. ZIP 이미지는 `store_bytes`(쓰기 전). 개인 페이지는 `private_pages` 앞에 원본 순서대로, 페이지 아래는 `afterBlockId`(없으면 끝) 뒤로 차례로.
- `previewCsv {spaceId, url, name, blockId?}` → `{columns:[{index,name,type,samples}], rows, types, target?}`.
- `mergeCsv {blockId, url, name, mapping?}` → `{added, newProperties, recordMap}`. 원본 규칙(이름으로 맞추기, 모르는 열은 새 텍스트 속성, 선택 옵션 더하기, 표 보기에 새 열). 원본 데이터베이스(그 블록의 collection, 부모가 그 블록)만, `read_and_write`.

- [ ] Step 1: 테스트 `test_import_markdown_private`, `test_import_under_page`, `test_import_csv_database`(형 지정·skip), `test_import_zip_export_layout`(하위 페이지·데이터베이스·이미지 → 새 파일은 가져온 사람 소유, 이미지 블록이 그 주소), `test_import_rules`, `test_import_foreign_upload`, `test_import_unreadable_file_link`, `test_zip_bomb`, `test_zip_slip`, `test_csv_limits`, `test_preview_csv`, `test_merge_csv`(새 속성·옵션·권한)
- [ ] Step 2~4
- [ ] Step 5: 커밋 `feat: 파일 가져오기와 CSV 합치기`

### Task 5: 내보내기 — `startPageExport`, `exportWorkspace`, 만료 작업

**Files:** Create `backend/app/transfer/snapshot.py`(가린 레코드 맵 모으기), `render.py`(그리기), `exports.py`(RPC·만료 작업); Modify `backend/app/files/store.py`(`delete_file(db, file_id)` 추가), `backend/app/main.py`; Test `backend/tests/test_export.py`

**Interfaces:**
- `startPageExport {blockId | block:{id}, format | exportOptions.exportType, includeSubpages | recursive, includeFiles | exportOptions.includeContents != 'no_files', flatten | exportOptions.flattenExportFiletree, includeComments, databaseView | collectionViewExportType, currentViews}` → `{url, exportURL, filename, fileName, pages, files}`. 읽을 수 없으면 404, 정책 403, PDF는 501.
- `exportWorkspace {spaceId, format}` → `{url, exportURL, filename, fileName}` + 받은 편지함 `export_completed`. 멤버 아니면 403, PDF 403. 개인 페이지(`Private/`), 워크스페이스 페이지(`Workspace/`), 참여한 팀(`Teamspaces/<이름>/`).
- 결과 배치는 원본과 같음: `제목 <32자리 ID>.md|.html`, 하위 페이지는 `제목 <ID>/` 폴더, 데이터베이스는 `.csv`(Markdown) 또는 표(HTML), 첨부는 페이지 폴더 안.

- [ ] Step 1: 테스트 `test_export_markdown`, `test_export_html`, `test_export_subpages_zip`, `test_export_database_csv`, `test_export_hides_unreadable`, `test_export_redacts_properties`, `test_export_files_only_readable`, `test_export_file_private`, `test_export_policy`, `test_export_pdf_501`, `test_export_workspace`(알림·폴더), `test_export_expire_job`
- [ ] Step 2~4
- [ ] Step 5: 커밋 `feat: 페이지·워크스페이스 내보내기`

## 사용자 확인

- Word·PDF·Excel·OPML·Evernote·Trello 가져오기를 이번에 빼도 되는지(화면 타일은 남아 있고 올리면 안내 문구가 나옴).
- 데이터베이스 내보내기에서 수식·롤업 값이 비고 "현재 보기"의 필터가 적용되지 않아도 되는지.
- 내보내기 결과 7일 보관, 워크스페이스 내보내기 알림.

## 다른 계획으로 넘긴 것

- 화면 영어 문구(가져오기 패널·내보내기 대화상자) 한국어화.
- 내보내기 정책 스위치(`disable_export`, `disable_move_to_space`)는 화면에서 엔터프라이즈 전용이라 지금은 켤 수 없음(서버는 지킴).
