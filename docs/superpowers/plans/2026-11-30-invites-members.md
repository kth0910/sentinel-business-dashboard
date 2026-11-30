# 초대·멤버 관리 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 워크스페이스 관리자가 이미 발급된 계정을 이메일로 워크스페이스에 넣고, 역할을 바꾸고, 내보낼 수 있게 한다. 팀스페이스를 만들고 멤버를 넣고 빼고 설정할 수 있게 한다. 설정 > 사람 화면과 팀스페이스 화면이 실제 서버와 함께 동작하게 한다.

**Architecture:** 멤버 관리는 litpage처럼 두 길로 저장한다. (1) 다른 사람의 레코드까지 바꾸는 일(워크스페이스 멤버 추가·내보내기, 기본 팀스페이스, 초대 링크로 참여)은 전용 RPC가 서버에서 권한을 확인한 뒤 새 통로 `ServerWrite`로 저장한다. `ServerWrite`는 `applyChanges`와 같은 전역 쓰기 잠금을 잡고, 버전을 올려 저장하고, 커밋 뒤 같은 방송 훅(`on_commit`)을 부른다. (2) 팀스페이스 만들기·참여·나가기·팀 멤버·팀 설정은 화면이 지금처럼 `applyChanges`로 보내고, `guard.py`가 원본 `authz.ts`·`policy.ts` 규칙대로 검사한다. RPC 모듈은 새 패키지 `backend/app/members/`에 기능별로 둔다.

**Tech Stack:** Python 3.15, FastAPI, SQLAlchemy 2.0 async + psycopg 3, PostgreSQL 17(JSONB), Alembic, pytest. 화면은 기존 React 19 + Vite(가져온 litpage 코드).

**Spec:** `docs/superpowers/specs/2026-11-25-daily-report-dashboard-design.md` (0장·0.1장·0.2장이 우선. 이 계획은 0.2장의 "초대"와 "사용자 구분" 결정을 구현한다)

**범위:** 원본 순서의 첫 묶음 "초대·멤버 관리". 원본 `api/handlers.ts`의 `inviteMembers`, `api/modules/workspace.ts`의 멤버 관련 부분, `membership.ts`의 팀스페이스 초대 링크, `teamspaces.ts`, `people.ts`, `multiAccount.ts`의 도메인 참여 입구, `requests.ts`의 팀 참여 요청을 다룬다. 페이지 공유(페이지 단위 권한·공개 링크·게스트)는 "공유" 계획에서 한다. 이 계획이 옮기지 않는 RPC는 맨 끝 "다른 계획으로 넘긴 것"에 있다.

**참고 원본(포팅 기준):** litpage f55fead, 저장소 밖 `C:\Users\sentinel\Desktop\기획\litpage-ref`(읽기만, 실행·설치 금지). 화면이 부르는 RPC 이름·인자·응답 모양은 `frontend/apps/web/src`의 `features/settings/sections/people.tsx`·`workspace.tsx`, `features/shell/teamspaces.tsx`, `features/shell/access/*`, `features/shell/invite.ts`, `features/home/PeoplePage.tsx`, `features/presence/PersonHoverCard.tsx`, `features/search/SearchModal.tsx`에서 확인했다.

## 이번 계획의 결정 [제안]

- **초대 = 기존 계정 추가만.** `inviteMembers`·`requestMembers`·`resolveMemberRequest`는 이메일마다 `users`에서 계정을 찾고, 하나라도 없으면 아무것도 바꾸지 않고 400 `등록되지 않은 이메일입니다: a@x.com, b@y.com`을 돌려준다. 원본의 계정 자동 생성(`createUser`)과 초대 메일(`sendWorkspaceInviteEmail`)은 옮기지 않는다. 일부만 추가하면 화면이 "N명 추가됨"으로 성공처럼 보이므로 요청 전체를 거절한다.
- **워크스페이스 초대 링크(`/invite/<code>`): 그대로 둔다.** 링크로는 로그인한(이미 발급된) 계정만 들어오므로 0.2 결정과 맞는다. 초대 메일이 없으니 사내 메신저로 링크를 전하는 방법이 쓸모 있다.
- **팀스페이스 초대 링크: 워크스페이스 멤버만 쓸 수 있다.** 멤버가 아닌 사람이 링크를 열면 `no_access`를 보여 주고, `requestMembershipByTeamInvite`는 거절한다. 원본도 기본 설정(`allow_external_member_requests` 꺼짐)에서는 똑같이 동작한다. 그리고 그 요청을 승인할 받은 편지함이 아직 없다.
- **허용 이메일 도메인 자동 참여: 숨기고 거절한다.** 사내 계정은 모두 같은 도메인이라 도메인 허용을 켜는 순간 사내 전원이 들어올 수 있게 되어 워크스페이스를 나누는 의미가 사라진다. 그리고 회원가입이 없어 "가입할 때 자동 참여"도 일어나지 않는다. 설정 > 일반의 "허용 이메일 도메인"은 숨기고, `getJoinableWorkspaces`는 빈 목록, `joinWorkspace`는 403을 돌려준다.
- **게스트: 이번에는 손대지 않는다.** 게스트는 페이지 공유로만 생기므로 "공유" 계획에서 다룬다. 설정 > 사람 > 게스트 탭이 부르는 `getWorkspaceGuests`는 빈 목록만 돌려준다(지금도 `allow_guests: false`라 게스트가 없다).
- **임시 멤버(만료일 있는 멤버)와 제한 멤버: 숨기고 거절한다.** 임시 멤버는 만료 처리 작업(스케줄러)이 필요하고, 제한 멤버(`restricted_member`)는 권한 계산에 아직 없다. 역할 메뉴의 임시 멤버 항목은 숨기고, 서버는 `restricted_member` 역할을 400으로 거절한다.
- **팀 멤버가 바뀌면 그 사람의 사이드바도 서버가 맞춘다(원본에 없는 동작).** 원본에서는 팀 소유자가 `applyChanges`로 다른 사람을 팀에 넣어도 그 사람의 `space_view.joined_teams`가 바뀌지 않아 사이드바에 팀이 나타나지 않는다(빼도 남는다). 서버의 다른 경로(기본 팀스페이스, 초대 링크 참여, 요청 승인)는 모두 `joined_teams`를 고치므로, `applyChanges`에서도 같은 호출 안에서 들어온 사람·빠진 사람의 `joined_teams`를 서버가 함께 고친다.
- **일반 멤버에게는 space 레코드의 `invite_link_code`와 `settings.member_requests`를 보내지 않는다(원본에 없는 보호).** 원본은 둘을 모든 멤버에게 보낸다. `member_requests`에는 아직 멤버가 아닌 사람의 이메일이 들어 있어서 "같은 워크스페이스에 없는 사람의 이메일 숨김" 규칙이 깨지고, 초대 링크는 "초대할 수 있는 사람에게만 보인다"고 화면에 적혀 있다.
- **`applyChanges`로 서버 전용 space 설정을 바꾸지 못하게 한다.** 지금은 소유자가 `settings.member_requests`·`groups`·`invite_link_enabled` 같은 값을 직접 써서 RPC 검사를 건너뛸 수 있다. 원본 `policy.ts` `spaceSettingsProblem`을 옮긴다.
- **팀 참여 요청(닫힌 팀스페이스의 "요청")은 다음 계획에서 한다.** 요청은 팀 소유자의 받은 편지함으로만 승인되는데, 받은 편지함은 "댓글·알림" 계획에서 만든다. 그때까지 `requestJoinTeam`은 403과 안내 문구를 돌려준다.
- **개발용 `join-workspace` 명령은 남기되 같은 함수를 쓰게 정리한다.** `seed.add_member`가 `ServerWrite`를 받게 바꿔 RPC와 CLI가 같은 코드를 쓰게 한다. 역할 선택지도 원본 워크스페이스 역할(`owner`, `membership_admin`, `editor`)로 맞춘다(지금의 `comment_only`·`reader`는 원본 워크스페이스 역할이 아니다).

## Global Constraints

- 화면에 새로 보이는 문구와 서버 오류 메시지는 모두 한국어. 제품 이름은 `CoolNotion!`.
- Python 3.15 시스템 인터프리터, uv `python-preference = "only-system"`. **새 Python 패키지는 넣지 않는다.** 시간대 검사는 표준 `zoneinfo`(Windows에서는 이미 설치된 `tzdata`)를 쓴다.
- 이 PC는 애플리케이션 제어 정책 때문에 `uv run alembic`, `uv run pytest` 같은 실행 파일 호출이 막힌다. 항상 `python -m` 형식을 쓴다.
  - 백엔드 테스트: `uv run --directory backend python -m pytest -q -p no:cacheprovider` (파일 하나만이면 뒤에 `tests/test_x.py`)
  - 마이그레이션: `uv run --directory backend python -m alembic upgrade head`
  - 화면 테스트: `pnpm --dir frontend/apps/web test`, 타입 검사: `pnpm --dir frontend/apps/web typecheck`
- 사람은 계정 ID(`users.id` = `lit_user` ID)로 구분한다. 로그인 방식(`app/auth/*`)은 고치지 않는다. **어떤 경로도 계정을 새로 만들지 않는다**(`create_user`는 기존 CLI·샘플 계정에서만).
- 원본 프로토콜과 같은 모양: RPC는 `POST /api/rpc/{name}`, 각 RPC의 응답 최상위 키는 Task마다 적은 원본 값 그대로. 레코드 맵은 `RecordMapBuilder`로 만든다.
- 다른 사람의 레코드를 바꾸는 서버 쓰기는 **반드시 `ServerWrite`(Task 1) 안에서** 한다. `ServerWrite`에 들어간 **뒤에** 레코드를 다시 읽고 판단한다(잠금 전에 읽은 값으로 쓰지 않는다). RPC 처리 함수에서 `put_record`·`seed.save`를 직접 부르지 않는다(예외: 기존 `ensure_user_records`).
- 권한은 서버가 확인한다. 오류는 기존 클래스로: 401 `UnauthorizedError("로그인이 필요합니다.")`, 400 `ValidationError`, 403 `PermissionDenied`, 404 `NotFoundError`.
- 기존 규칙을 깨지 않는다: 같은 워크스페이스 멤버가 아닌 사람에게는 `lit_user.email`을 빼고 보낸다(`UserVisibility`). 사람 레코드는 `RecordMapBuilder.add("lit_user", rec, "reader")`로 넣는다.
- 서버는 프로세스 하나(uvicorn 워커 1개). 원본의 요청 횟수 제한(`hit()`)과 감사 기록(`audit()`)은 옮기지 않는다.
- 비밀번호·토큰 값은 계획·코드·로그 어디에도 적지 않는다. 샘플 계정 비밀번호는 `backend/.env`의 `SAMPLE_USER_PASSWORD`를 읽는다.
- 임시 파일(pytest 캐시, 로그, 빌드 결과, 스크린샷)은 커밋하지 않는다. `git add`는 경로를 하나씩. 테스트는 `-p no:cacheprovider`로 돌린다.
- 커밋 단계마다 `AGENTS.md`대로 개발 로그 `docs/agent_dev_log/YYYY-MM-DD.md`(작업한 날짜)를 먼저 갱신하고 커밋한다. 이 계획(과 2026-11-30에 이어서 진행하는 다음 계획들)의 작업별 커밋은 사용자가 일괄 승인했다(2026-11-30). 각 Step 5의 "승인을 받아"는 이 일괄 승인으로 충족된다. 구현 담당(서브에이전트)은 커밋하지 않고 변경만 남기며, 커밋은 진행자가 한다. 푸시는 따로 확인한다.

## Review Focus

- **등록되지 않은 이메일이 섞인 초대**: 관리자가 `kim@example.com, nobody@example.com`을 함께 넣으면 아무도 추가되지 않고, 계정도 생기지 않으며, 어떤 이메일이 문제인지 한국어로 나와야 한다 → Task 2 `test_invite_unregistered_email_creates_nothing`, Task 4 `test_request_unregistered_email_refused`.
- **마지막 소유자**: 소유자가 한 명뿐인 워크스페이스에서 그 사람을 강등·내보내기하거나, 다른 멤버가 있는데 그 사람이 나가면 거절돼야 한다(소유자 없는 워크스페이스가 남지 않게) → Task 3 `test_last_owner_cannot_be_demoted`, `test_cannot_remove_last_owner`, `test_last_owner_cannot_leave_with_others`.
- **멤버가 아닌 사람의 이메일 노출**: 멤버 추가 요청 목록, 사람 디렉터리의 게스트, 내보낸 사람의 화면에서 같은 워크스페이스가 아닌 사람의 이메일이 보이면 안 된다 → Task 4 `test_space_record_hides_requests_and_link_from_members`, Task 10 `test_directory_hides_guest_email`, Task 3 `test_remove_member_detaches`(내보낸 뒤 관리자 이메일이 안 보임).
- **두 관리자의 동시 변경**: 두 사람이 거의 동시에 멤버를 추가하거나 역할을 바꿔도 한쪽 변경이 사라지면 안 된다(서버 쓰기는 잠금 뒤 최신 값을 다시 읽는다) → Task 1 `test_server_writes_are_serialized`.
- **내보낸 사람·팀에서 뺀 사람의 사이드바**: 내보낸 사람의 열린 탭에는 사이드바가 닫히는 변경(`space_view.alive = false`)은 가지만 워크스페이스 레코드는 더 가지 않아야 하고, 팀에서 뺀 사람의 사이드바에서는 그 팀이 사라져야 한다 → Task 3 `test_remove_member_broadcasts_dead_sidebar`, Task 6 `test_removed_team_member_loses_sidebar_entry`.

---

### Task 1: 서버 쓰기 통로(ServerWrite)와 멤버 추가 함수 정리

**Files:**
- Create: `backend/app/records/serverwrite.py`
- Modify: `backend/app/records/apply.py` (커밋 뒤 훅 실행을 `run_commit_hooks`로 분리)
- Modify: `backend/app/records/seed.py` (`add_member`가 `ServerWrite`를 받게, `space_view_of` 추가)
- Modify: `backend/app/records/permissions.py` (`WORKSPACE_ROLES`)
- Modify: `backend/app/dev/join_workspace.py`, `backend/app/cli.py`
- Test: `backend/tests/test_server_write.py`, Modify: `backend/tests/test_join_workspace.py`

**Interfaces:**
- Consumes: `apply.WRITE_LOCK_KEY`, `apply.Change`, `apply._commit_hooks`, `store.get_record`·`put_record`, `recordmap.RecordMapBuilder`, `permissions.Lookup`
- Produces:
  - `apply.py`: `async def run_commit_hooks(changes: list[Change], origin_client_id: str | None) -> None` — 등록된 훅을 차례로 부르고 실패는 기록만 한다(지금 `apply_transactions` 끝의 반복문을 옮긴 것, `apply_transactions`도 이것을 부른다).
  - `serverwrite.py`: `class ServerWrite` (async 컨텍스트 관리자)
    - `__init__(self, db: AsyncSession, origin_client_id: str | None = None)`
    - `__aenter__` → `SELECT pg_advisory_xact_lock(WRITE_LOCK_KEY)` 후 `self`
    - `__aexit__` → 예외가 없으면 `db.commit()` 다음 `run_commit_hooks(self.changes, origin_client_id)`. 예외면 `db.rollback()`하고 예외를 그대로 올린다(훅 안 부름).
    - `async get(self, table: str, id: str | None) -> dict | None` — 잠금 뒤 DB의 최신 값(이번 쓰기에서 저장한 값 포함)
    - `async save(self, table: str, rec: dict) -> dict` — `version = 저장된 version + 1`(없으면 1), `put_record`, `Change` 기록. 같은 레코드를 여러 번 저장하면 마지막 값 하나만 남긴다.
    - `publish(self, table: str, rec: dict) -> None` — 저장하지 않고 방송에만 넣는다(버전 그대로).
    - `changes: list[Change]` — 저장·게시한 순서. `Change.space_id`는 `rec["space_id"]`, space면 `rec["id"]`, 그 밖에는 `None`.
    - `async record_map(self, user_id: str) -> dict` — `changes`의 레코드를 그 사용자 권한으로 담은 `RecordMapBuilder(Lookup(db), user_id).map`(커밋 뒤에 부른다)
  - `seed.py`:
    - `async def space_view_of(db: AsyncSession, user_id: str, space_id: str) -> dict | None` — 원본 `notify.ts` `spaceViewOf`: `user_root.space_views` 중 `space_id`가 같고 `parent_id`가 본인이며 `alive`가 `False`가 아닌 것
    - `async def add_member(w: ServerWrite, space_id: str, user_id: str, role: str) -> None` — 동작은 지금과 같다(공간 권한 추가·교체, 살아 있는 space_view가 없을 때만 새로 만들고 user_root에 붙임, 기본 팀 멤버 추가). 모든 저장은 `w.save`, 그 사람의 `lit_user`는 `w.publish`(다른 멤버 화면에 이름이 바로 보이게). space가 없으면 `ValueError("워크스페이스 레코드가 없습니다.")`.
  - `permissions.py`: `WORKSPACE_ROLES: tuple[str, ...] = ("owner", "membership_admin", "editor")` (원본 `MEMBER_ROLES`)
  - `join_workspace(db, email, space_id, role, app_env)`: `role`이 `WORKSPACE_ROLES` 밖이면 `ValueError(f"알 수 없는 역할입니다: {role}")`. `ensure_user_records`와 `add_member`를 `async with ServerWrite(db)` 안에서 부른다(명시적 `db.commit()`은 없앤다). CLI `--role` 선택지는 `WORKSPACE_ROLES`, 기본값 `editor`.

- [ ] **Step 1: 실패하는 테스트 작성** — `test_server_write.py`(공간 레코드 하나를 `seed.save`로 넣고 커밋해 두고 시작. 훅은 `monkeypatch.setattr(apply_module, "_commit_hooks", [capture])`로 잡는다):
  - `test_server_write_saves_with_version_and_runs_hooks`: `async with ServerWrite(db, "c1") as w:` 안에서 `w.get`으로 읽어 이름을 바꿔 `w.save` → 저장된 `version == 2`, 훅이 한 번 불리고 받은 변경은 그 space 하나, origin `"c1"`, `space_id`는 그 space ID
  - `test_server_write_rolls_back_on_error`: 블록 안에서 `save` 뒤 `RuntimeError` → 예외가 밖으로 나오고, 저장된 값은 그대로(`version == 1`), `current_lsn` 그대로, 훅 안 불림
  - `test_server_writes_are_serialized`: `test_engine`으로 세션 두 개. A가 블록 안에서 `asyncio.Event`로 신호를 준 뒤 0.2초 기다렸다가 저장하는 동안 B가 `ServerWrite`에 들어간다 → B의 `get`이 A가 저장한 값(`version == 2`)을 보고, B가 저장하면 `version == 3`
  - `test_publish_broadcasts_without_saving`: `w.publish("lit_user", rec)` → 훅이 그 레코드를 받고, DB의 version은 그대로
  - `test_join_workspace.py` 수정: `add_member(db, ...)`를 쓰던 곳은 `async with ServerWrite(db) as w: await add_member(w, ...)`로, `"reader"`로 넣던 테스트는 `"membership_admin"` → `"editor"` 순서로 바꾼다. 추가: `test_join_workspace_rejects_unknown_role`(`"reader"` → `ValueError`, 메시지에 `알 수 없는 역할`)
- [ ] **Step 2: 실패 확인** — `uv run --directory backend python -m pytest -q -p no:cacheprovider tests/test_server_write.py tests/test_join_workspace.py` → import 오류로 FAIL
- [ ] **Step 3: 구현** — `serverwrite.py`, `run_commit_hooks` 분리, `seed.py`·`permissions.py`·`join_workspace.py`·`cli.py` 수정. 순환 import를 피하려고 `seed.py`는 `ServerWrite`를 `TYPE_CHECKING` 안에서만 불러오고, `serverwrite.py`는 `seed`를 불러오지 않는다.
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 그리고 전체 백엔드 테스트 PASS
- [ ] **Step 5: 커밋** — 개발 로그 갱신 후 승인을 받아 `git add backend/app/records/serverwrite.py backend/app/records/apply.py backend/app/records/seed.py backend/app/records/permissions.py backend/app/dev/join_workspace.py backend/app/cli.py backend/tests/test_server_write.py backend/tests/test_join_workspace.py docs/agent_dev_log/YYYY-MM-DD.md` → `refactor: 서버 쓰기 통로(ServerWrite)와 멤버 추가 함수 정리`

### Task 2: 기존 계정만 워크스페이스 멤버로 추가(inviteMembers)와 초대 대상 조회

**Files:**
- Create: `backend/app/members/__init__.py`, `backend/app/members/common.py`, `backend/app/members/workspace.py`
- Modify: `backend/app/main.py` (`import app.members.workspace  # noqa: F401`)
- Create: `backend/tests/members_fixtures.py` (테스트 도우미, 수집 대상 아님)
- Test: `backend/tests/test_members_invite.py`

**Interfaces:**
- Consumes: Task 1 `ServerWrite`·`add_member`·`WORKSPACE_ROLES`, `seed.ensure_user_records`, `auth.users.find_user_by_email`, `permissions.is_space_admin`·`is_space_member`
- Produces:
  - `common.py`:
    - `def require_user(ctx: RpcContext) -> str`
    - `async def load_space(db: AsyncSession, space_id: Any) -> dict` — 없으면 404 `워크스페이스를 찾을 수 없습니다.` (`ServerWrite` 안에서는 `w.db`를 넘긴다)
    - `def role_of(space: dict, user_id: str) -> str` (user_permission 역할, 없으면 `"none"`), `def owners(space) -> list[str]`, `def member_ids(space) -> list[str]` (user_permission이고 역할이 `none`이 아닌 사람)
    - `def require_admin(space, user_id) -> None` — 403 `워크스페이스 소유자와 멤버 관리자만 할 수 있습니다.`
    - `def require_member(space, user_id) -> None` — 403 `이 워크스페이스의 멤버가 아닙니다.`
    - `def check_role(role: Any) -> str` — `restricted_member`면 400 `제한 멤버는 지원하지 않습니다.`, `WORKSPACE_ROLES` 밖이면 400 `알 수 없는 역할입니다.`
    - `def parse_emails(raw: Any, limit: int = 100) -> list[str]` — 리스트가 아니면 `[]`. 앞뒤 공백 제거, 소문자, 빈 값 무시, 중복 제거(처음 순서 유지), 앞에서 `limit`개. 254자 초과나 `^[^@\s]+@[^@\s]+\.[^@\s]+$` 불일치면 400 `“{email}”은(는) 올바른 이메일 주소가 아닙니다.`
    - `async def users_by_email(db, emails: list[str]) -> list[User]` — 하나라도 없으면 400 `등록되지 않은 이메일입니다: ` + 없는 이메일들을 `, `로 이은 것(입력 순서)
  - `workspace.py`:
    - `async def invite_existing(w: ServerWrite, space: dict, actor_id: str, emails: list[str], role: str) -> list[str]` — `check_role`, `role == "owner"`인데 행위자가 소유자가 아니면 403 `워크스페이스 소유자만 소유자를 추가할 수 있습니다.`, `users_by_email`(실패하면 아무것도 저장하지 않은 상태로 예외), 각 계정 `ensure_user_records` 후 멤버가 아니면 `add_member`(이미 멤버면 역할을 바꾸지 않는다), 입력 순서의 user ID 목록을 돌려준다.
    - RPC `inviteMembers {spaceId, emails, role}` → `{"userIds": [...]}` (원본 `handlers.ts`). 순서: `require_user` → `ServerWrite` → `load_space` → `require_admin` → `parse_emails` → `invite_existing(role 기본값 "editor")`. 이메일이 비면 `{"userIds": []}`.
    - RPC `lookupInvitees {spaceId, emails}` → `{"invitees": [{"email", "name"?, "profilePhoto"?}]}` (원본 `workspace.ts`). 멤버만(아니면 403), 형식이 맞는 이메일만 20개. 계정이 없거나 `user_settings.settings.profile_discoverable`이 `False`면 `{"email"}`만, 있으면 `lit_user`의 `name`·`profile_photo`(빈 값은 키를 뺀다).
  - `members_fixtures.py`: `call(client, name, body=None)`, `as_user(client, email)`(로그아웃 후 로그인, user ID 반환), `async def add_now(db, space_id, user_id, role)`(`ServerWrite` 안에서 `ensure_user_records`+`add_member`), 픽스처 `mws(client, db)` — 홍길동 u1(`hong@`), 김철수 u2(`kim@`), 이영희 u3(`lee@`), 박민수 u4(`park@`) 계정(비밀번호 `secret-123`), u1이 `영업팀` 워크스페이스를 만들고 u1로 로그인한 상태. `{"u1".."u4", "space", "team"(기본 팀), "team_home"}`을 돌려준다. 픽스처 `hooks(monkeypatch)` — `apply_module._commit_hooks`를 잡는 함수 하나로 바꾸고 `(변경 목록, origin)` 리스트를 돌려준다.

- [ ] **Step 1: 실패하는 테스트 작성** — `test_members_invite.py`(`from tests.members_fixtures import ...`):
  - `test_invite_adds_registered_account`: `inviteMembers {"emails": ["kim@example.com"], "role": "editor"}` → 200, `{"userIds": [u2]}`. space 권한에 u2 `editor`. u2로 로그인한 `loadAccountData`에 그 space와 팀 `일반`이 있고, u2 space_view의 `joined_teams`에 기본 팀
  - `test_invite_unregistered_email_creates_nothing`: `["kim@example.com", "nobody@example.com"]` → 400, `message == "등록되지 않은 이메일입니다: nobody@example.com"`. `users` 행 수 4 그대로, u2는 space 권한에 없음, `current_lsn` 그대로
  - `test_invite_email_is_case_insensitive`: `[" KIM@Example.COM "]` → u2 추가
  - `test_invite_invalid_email_400`: `["not-an-email"]` → 400, 메시지에 `올바른 이메일 주소가 아닙니다`
  - `test_invite_requires_admin`: u2(`editor` 멤버)가 u3 초대 → 403, u4(비멤버) → 403, 비로그인 → 401
  - `test_only_owner_adds_owner`: u2를 `membership_admin`으로 넣고 u2가 u3을 `owner`로 → 403, `editor`로 → 200
  - `test_invite_keeps_existing_role`: u2가 `membership_admin`일 때 `editor`로 다시 초대 → 역할 `membership_admin` 그대로, `userIds == [u2]`
  - `test_invite_rejects_unknown_and_restricted_roles`: `restricted_member` → 400 `제한 멤버는 지원하지 않습니다.`, `reader` → 400 `알 수 없는 역할입니다.`
  - `test_invite_broadcasts_space_and_sidebar`: `hooks`로 잡은 변경의 표 이름에 `space`, `space_view`(u2 것), `user_root`(u2), `team`, `lit_user`(u2)가 모두 있다
  - `test_lookup_invitees`: u2 계정 → `{"email": "kim@example.com", "name": "김철수"}`, 없는 계정 → `{"email": "nobody@example.com"}`만. u2의 `user_settings.settings.profile_discoverable = False`로 저장 후 → `{"email"}`만. u4가 부르면 403
- [ ] **Step 2: 실패 확인** — `uv run --directory backend python -m pytest -q -p no:cacheprovider tests/test_members_invite.py` → FAIL
- [ ] **Step 3: 구현** — 위 Interfaces대로 `members/` 패키지와 RPC 등록
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 전체 백엔드 테스트 PASS
- [ ] **Step 5: 커밋** — 개발 로그 갱신, 승인 후 `git add backend/app/members/__init__.py backend/app/members/common.py backend/app/members/workspace.py backend/app/main.py backend/tests/members_fixtures.py backend/tests/test_members_invite.py docs/agent_dev_log/YYYY-MM-DD.md` → `feat: 기존 계정만 워크스페이스 멤버로 추가`

### Task 3: 역할 바꾸기·내보내기·나가기

**Files:**
- Modify: `backend/app/members/common.py`, `backend/app/members/workspace.py`
- Test: `backend/tests/test_members_roles.py`

**Interfaces:**
- Consumes: Task 1 `ServerWrite`·`space_view_of`, Task 2 `common.*`·`invite_existing`
- Produces:
  - `common.py`: `async def detach_member(w: ServerWrite, space: dict, user_id: str) -> dict` — 원본 `workspace.ts` `detachMember`: space 권한에서 그 사람의 user_permission을 빼서 저장, 그 사람의 space_view를 `alive: False`로, user_root의 `space_views`에서 빼고 `left_spaces`에 space ID를 붙임, 그 공간 팀들의 `membership`에서 뺌. 저장한 space를 돌려준다.
  - RPC `setMemberRole {spaceId, userId, role}` → `{"recordMap"}`: `require_admin`, `check_role`. 행위자가 소유자가 아니면 `owner`로 바꾸거나 소유자의 역할을 바꾸지 못한다(403 `워크스페이스 소유자만 소유자 역할을 바꿀 수 있습니다.`). 대상이 멤버가 아니면 404 `워크스페이스 멤버가 아닙니다.`. 유일한 소유자를 다른 역할로 → 400 `워크스페이스에는 소유자가 한 명 이상 있어야 합니다.`
  - RPC `removeMember {spaceId, userId}` → `{"recordMap"}`: `require_admin`. 소유자가 아닌 관리자가 소유자를 → 403 `워크스페이스 소유자만 소유자를 내보낼 수 있습니다.`, 유일한 소유자 → 400(위와 같은 문구), 멤버가 아니면 404. `detach_member`.
  - RPC `leaveSpace {spaceId}` → `{}`: 멤버가 아니면 403. 유일한 소유자이고 다른 user_permission이 있으면 400 `나가기 전에 다른 사람을 워크스페이스 소유자로 지정하세요.` (혼자인 소유자는 나갈 수 있다, 원본과 같음). `detach_member`.

- [ ] **Step 1: 실패하는 테스트 작성** — `test_members_roles.py`(멤버는 `add_now`로 넣는다):
  - `test_set_member_role_by_owner`: u2 `editor` → `membership_admin` → 200, 응답 `recordMap.space`의 u2 권한이 `membership_admin`
  - `test_membership_admin_cannot_touch_owners`: u2 `membership_admin`이 u1을 `editor`로 → 403, u3을 `owner`로 → 403, u3을 `membership_admin`으로 → 200
  - `test_editor_cannot_change_roles`: u2 `editor`가 u3 역할 변경 → 403
  - `test_last_owner_cannot_be_demoted`: u1이 자신을 `editor`로 → 400 `워크스페이스에는 소유자가 한 명 이상 있어야 합니다.`. u2를 `owner`로 만든 뒤에는 → 200
  - `test_set_role_of_non_member_404`: u4 → 404
  - `test_remove_member_detaches`: u1이 u2를 내보냄 → space 권한에 u2 없음, u2 space_view `alive is False`, u2 user_root `space_views`에 그 ID 없음·`left_spaces`에 space ID, 기본 팀 `membership`에 u2 없음. u2로 로그인하면 `loadAccountData`에 그 space 없음, `loadPage(team_home)`의 `recordMap`에 그 블록 없음, `fetchRecords`로 받은 u1 `lit_user`에 `email` 키 없음
  - `test_cannot_remove_last_owner`: u2 `membership_admin`이 u1을 → 403, 혼자 소유자인 u1이 자신을 `removeMember` → 400
  - `test_remove_member_broadcasts_dead_sidebar`: `hooks`로 잡은 변경에 u2 space_view(`alive: False`)와 space가 있고, `await record_role(Lookup(db), "space", 새 space 값, u2) == "none"`
  - `test_leave_space`: u2가 나감 → `{}`, 효과는 `test_remove_member_detaches`와 같음
  - `test_last_owner_cannot_leave_with_others`: u2가 멤버일 때 u1 → 400 `나가기 전에 다른 사람을 워크스페이스 소유자로 지정하세요.`, u4(비멤버) → 403
  - `test_rejoin_after_leave`: u2가 나간 뒤 다시 초대 → 새 space_view(`alive` 참), `loadAccountData`에 space가 다시 보임
- [ ] **Step 2: 실패 확인** — `uv run --directory backend python -m pytest -q -p no:cacheprovider tests/test_members_roles.py` → FAIL
- [ ] **Step 3: 구현**
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 전체 백엔드 테스트 PASS
- [ ] **Step 5: 커밋** — 개발 로그 갱신, 승인 후 `git add backend/app/members/common.py backend/app/members/workspace.py backend/tests/test_members_roles.py docs/agent_dev_log/YYYY-MM-DD.md` → `feat: 워크스페이스 역할 바꾸기·내보내기·나가기`

### Task 4: 멤버 추가 요청·승인과 space 레코드 보호

**Files:**
- Create: `backend/app/members/requests.py`
- Modify: `backend/app/main.py`, `backend/app/records/recordmap.py`, `backend/app/realtime/access.py`, `backend/app/records/guard.py`
- Test: `backend/tests/test_members_requests.py`

**Interfaces:**
- Consumes: Task 2 `invite_existing`·`parse_emails`·`users_by_email`·`require_member`·`require_admin`
- Produces:
  - RPC `requestMembers {spaceId, emails}` → `{"request": {"id", "emails", "requested_by", "created_time"}, "recordMap"}` (원본 `workspace.ts`): 멤버만(403), `settings.allow_member_requests`가 `False`면 403 `워크스페이스 소유자가 멤버 추가 요청을 꺼 두었습니다.`, 이메일이 비면 400 `이메일 주소를 하나 이상 입력하세요.`, `users_by_email`로 등록 여부 확인(계정을 만들지 않음), `settings.member_requests` 끝에 추가. 관리자 받은 편지함 알림은 "댓글·알림" 계획에서 붙인다.
  - RPC `resolveMemberRequest {spaceId, requestId, approve}` → `{"userIds", "recordMap"}`: `require_admin`, 없으면 404 `요청을 찾을 수 없습니다.`. 승인이면 `invite_existing(..., role="editor")`(실패하면 요청은 남는다), 승인·거절 모두 그 요청을 목록에서 뺀다. `recordMap`에 추가된 사람의 `lit_user`(reader)도 넣는다. 원본의 `team_id` 요청 처리(`memberRequestResolved`)는 팀 링크 요청을 받지 않으므로(Task 8) 옮기지 않는다.
  - `recordmap.py`: `def redact_space(space: dict, viewer_id: str | None) -> dict` — 보는 사람이 그 공간의 소유자·멤버 관리자가 아니면 `invite_link_code`와 `settings.member_requests`를 뺀 사본을 돌려준다(원본 dict는 바꾸지 않는다). `RecordMapBuilder.add`가 `space`일 때 적용한다.
  - `realtime/access.py`: `DbAccess.view`가 `space`이면 `redact_space(rec, user_id)`(DB를 열지 않는다)
  - `guard.py`: space 수정 규칙을 원본 `policy.ts` `spaceSettingsProblem`으로 바꾼다. `pages`만 바꾸는 경우는 지금 규칙 그대로. 그 밖의 키가 있으면: 관리자가 아니면 거절. `settings`는 바뀐 하위 키마다 `SERVER_SPACE_SETTINGS`(원본 값: `allowed_email_domains`, `member_requests`, `upgrade_requests`, `plan_changed_time`, `groups`, `custom_emojis`, `invite_link_enabled`, `mcp_clients_restricted`, `mcp_clients_approved`, `mcp_client_names`, `template_gallery`)면 누구든 거절, 소유자가 아니면 `restrict_group_creation`만 허용. `settings`가 아닌 키는 소유자만, 단 `default_team_ids`는 멤버 관리자도. `_SPACE_FORBIDDEN`은 그대로 먼저 본다.

- [ ] **Step 1: 실패하는 테스트 작성** — `test_members_requests.py`:
  - `test_member_requests_members`: u2(`editor`)가 `["lee@example.com"]` 요청 → 200, `request.emails == ["lee@example.com"]`, `requested_by == u2`. DB의 space `settings.member_requests` 길이 1
  - `test_request_unregistered_email_refused`: `["nobody@example.com"]` → 400 `등록되지 않은 이메일입니다: nobody@example.com`, `member_requests` 없음, `users` 행 수 그대로
  - `test_request_needs_membership_and_setting`: u4 → 403. u1이 `applyChanges`로 `settings.allow_member_requests = False` → u2 요청 → 403
  - `test_resolve_member_request_approve`: u1 승인 → `userIds == [u3]`, u3이 `editor` 멤버, 요청이 목록에서 빠짐
  - `test_resolve_member_request_decline`: 거절 → 요청 빠짐, u3은 멤버 아님
  - `test_resolve_requires_admin`: u2 → 403, 없는 `requestId` → 404
  - `test_space_record_hides_requests_and_link_from_members`: 요청이 하나 있을 때 u2의 `loadAccountData` space 값에 `invite_link_code` 없음·`settings`에 `member_requests` 없음, u1 것에는 둘 다 있음. `await DbAccess().view("space", rec, u2)`에도 둘 다 없고, u1이면 `rec`와 같음
  - `test_server_settings_not_writable_by_apply_changes`: u1이 `applyChanges`로 `settings` `update` `{"member_requests": []}` → 403, `{"groups": []}` → 403, `{"invite_link_enabled": False}` → 403, `{"page_view_analytics": False}` → 200
  - `test_membership_admin_space_fields`: u2 `membership_admin`이 `settings` `{"restrict_group_creation": True}` → 200, `{"page_view_analytics": False}` → 403, `name` 변경 → 403
- [ ] **Step 2: 실패 확인** — `uv run --directory backend python -m pytest -q -p no:cacheprovider tests/test_members_requests.py` → FAIL
- [ ] **Step 3: 구현** — 기존 `test_apply_changes.py`의 space 규칙 테스트(소유자 이름 변경 200, `plan_type` 403)가 그대로 통과해야 한다
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 전체 백엔드 테스트 PASS
- [ ] **Step 5: 커밋** — 개발 로그 갱신, 승인 후 `git add backend/app/members/requests.py backend/app/main.py backend/app/records/recordmap.py backend/app/realtime/access.py backend/app/records/guard.py backend/tests/test_members_requests.py docs/agent_dev_log/YYYY-MM-DD.md` → `feat: 멤버 추가 요청·승인과 space 레코드 보호`

### Task 5: 워크스페이스 초대 링크

**Files:**
- Create: `backend/app/members/invite_link.py`
- Modify: `backend/app/main.py`
- Test: `backend/tests/test_invite_link.py`

**Interfaces:**
- Consumes: Task 1 `ServerWrite`·`add_member`, Task 2 `require_admin`·`load_space`, `seed.ensure_user_records`, `store.records`
- Produces (원본 `workspace.ts`):
  - `INVITE_CODE_RE = re.compile(r"^[\w-]{10,64}$")`
  - RPC `resetInviteLink {spaceId}` → `{"code", "recordMap"}`: `require_admin`, 새 코드 `secrets.token_urlsafe(15)`
  - RPC `setInviteLinkEnabled {spaceId, enabled}` → `{"recordMap"}`: `require_admin`, `settings.invite_link_enabled = bool(enabled)`, 코드가 비어 있으면 새로 만든다
  - RPC `joinSpaceByInviteLink {code}` → `{"spaceId", "domain"}`: 로그인 필요. 코드가 `INVITE_CODE_RE`에 맞지 않거나 `records`에서 `tbl='space'`이고 `data->>'invite_link_code'`가 같은 공간이 없으면 404 `초대 링크가 올바르지 않거나 재설정되었습니다.`. `settings.invite_link_enabled`가 `False`면 403 `초대 링크가 꺼져 있습니다. 워크스페이스 관리자에게 직접 추가를 요청하세요.`. 멤버가 아니면 `ensure_user_records` 후 `add_member(..., "editor")`, 이미 멤버면 아무것도 바꾸지 않는다.

- [ ] **Step 1: 실패하는 테스트 작성** — `test_invite_link.py`(코드는 DB의 space 레코드에서 읽는다):
  - `test_join_by_invite_link`: u2가 u1 공간의 코드로 참여 → 200 `{"spaceId", "domain"}`, u2가 `editor` 멤버, `loadAccountData`에 space
  - `test_join_twice_keeps_role`: u2가 `membership_admin`일 때 링크로 다시 참여 → 역할 그대로
  - `test_reset_invite_link_invalidates_old`: 재설정 → 새 코드가 이전과 다름, 이전 코드로 참여 → 404 `초대 링크가 올바르지 않거나 재설정되었습니다.`
  - `test_disabled_invite_link_refused`: `setInviteLinkEnabled false` → 저장된 `settings.invite_link_enabled is False`, 참여 → 403
  - `test_invite_link_admin_only`: u2(`editor`)가 재설정·켜고 끄기 → 403
  - `test_join_rejects_blank_or_malformed_code`: `""`, `"   "`, `"abc"`, `"%%%%%%%%%%%%"` → 404, `current_lsn` 그대로
  - `test_join_requires_login`: 비로그인 → 401
- [ ] **Step 2: 실패 확인** — `uv run --directory backend python -m pytest -q -p no:cacheprovider tests/test_invite_link.py` → FAIL
- [ ] **Step 3: 구현**
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 전체 백엔드 테스트 PASS
- [ ] **Step 5: 커밋** — 개발 로그 갱신, 승인 후 `git add backend/app/members/invite_link.py backend/app/main.py backend/tests/test_invite_link.py docs/agent_dev_log/YYYY-MM-DD.md` → `feat: 워크스페이스 초대 링크`

### Task 6: 팀스페이스 멤버 규칙 보강과 사이드바 맞추기

**Files:**
- Modify: `backend/app/records/guard.py` (`_check_team`, `_creation_problem`)
- Create: `backend/app/records/teamsync.py`
- Modify: `backend/app/records/apply.py` (`_apply_locked`에서 teamsync 결과를 더함)
- Test: `backend/tests/test_teamspaces.py`

**Interfaces:**
- Consumes: Task 1 `space_view_of`, `TxGuard.stored`, `apply.Change`
- Produces:
  - `guard.py`:
    - `_check_team`: 팀 소유자·워크스페이스 관리자가 아닌 사람의 `membership` 변경은 스스로 들어가기·나가기 외에 원본 `policy.ts` `memberInviteAllowed`일 때만 허용 — 바꾸기 전 팀 멤버이고, 팀이 `open`이거나 `settings.invite_access != "owners"`, 새로 들어오는 사람은 역할 `member`이고 워크스페이스 멤버, 기존 사람의 역할은 그대로, `owner`는 빠지지 않는다. (지금 주석 "멤버 초대 권한은 아직 없다"를 지운다.)
    - `_creation_problem("team")`: space `settings.limit_team_creation`이 참이고 만드는 사람이 워크스페이스 소유자가 아니면 거절(원본 `policy.ts` `create_teamspace`)
  - `teamsync.py`: `async def team_sidebar_changes(lookup: Lookup, actor_id: str, changed: dict[str, Change], stored: dict[str, dict | None]) -> list[Change]` — `changed`의 `team:*`마다 `stored`의 값(새로 만든 팀은 `None` → 빈 멤버)과 최종 값의 `membership` user ID를 비교한다. 들어온 사람(행위자 제외)은 `space_view_of(lookup.db, 그 사람, 팀 space_id)`의 `joined_teams` 끝에 팀 ID를 붙이고, 빠진 사람(행위자 제외)은 `joined_teams`에서 뺀다. space_view가 없거나 이미 그 상태면 건너뛴다. 돌려준 `Change`의 `space_id`는 팀의 space ID.
  - `apply.py` `_apply_locked`: `guard.finalize()` 통과 뒤, 모양 검사·저장 반복문 전에 `team_sidebar_changes(lookup, user_id, changed, guard.stored)`의 결과를 `changed[f"space_view:{id}"]`로 넣는다(버전 +1, `applied_tx_ids`는 이전 값 유지, 방송 포함).

- [ ] **Step 1: 실패하는 테스트 작성** — `test_teamspaces.py`(`mws` + `add_now`로 u2·u3을 `editor` 멤버로. 팀 생성·수정은 `test_apply_changes.py`의 `op`·`tx`·`apply` 도우미로):
  - `test_member_creates_team_and_joins`: u2가 open 팀을 만들고(`team` `set`, 자기 space_view `joined_teams` `listAfter`) → 200
  - `test_limit_team_creation_owner_only`: u1이 `settings.limit_team_creation = True` → u2 팀 생성 403, u1 200
  - `test_open_team_member_can_add_member`: 기본 팀(open)의 멤버 u2가 u3을 `member`로 추가 → 200
  - `test_member_cannot_promote_or_remove_owner`: u2가 u3을 `owner`로 추가 → 403, u1(소유자) 제거 → 403, 자기 역할을 `owner`로 → 403
  - `test_closed_team_owner_only_invites`: u1이 기본 팀 `settings`를 `{"type": "closed", "invite_access": "owners"}`로 → u2가 u3 추가 → 403
  - `test_team_member_must_be_workspace_member`: u1이 u4(비멤버)를 팀에 → 403
  - `test_added_member_gets_team_in_sidebar`: u1이 팀 T(멤버 u1뿐)를 만든 뒤 u2를 추가 → u2 space_view `joined_teams` 끝에 T, 그 space_view version +1, `hooks`의 변경에 u2 space_view가 있음, u1 응답 `recordMap`에는 u2 space_view가 없음
  - `test_new_team_with_members_lands_in_sidebars`: u1이 한 호출에서 `membership: [u1 owner, u2 member]`로 팀을 만듦 → u2 `joined_teams`에 그 팀
  - `test_removed_team_member_loses_sidebar_entry`: 위 T에서 u2를 뺌 → u2 `joined_teams`에 T 없음
  - `test_self_join_and_leave_unchanged`: u3이 화면처럼 스스로 참여(팀 `membership` 갱신 + 자기 `joined_teams` `listAfter`) → `joined_teams`에 T가 한 번만, 나가기(`listRemove`)도 오류 없이 한 번 빠짐
- [ ] **Step 2: 실패 확인** — `uv run --directory backend python -m pytest -q -p no:cacheprovider tests/test_teamspaces.py` → FAIL
- [ ] **Step 3: 구현** — 기존 `test_apply_changes.py::test_team_settings_owner_only`가 그대로 통과해야 한다
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 전체 백엔드 테스트 PASS
- [ ] **Step 5: 커밋** — 개발 로그 갱신, 승인 후 `git add backend/app/records/guard.py backend/app/records/teamsync.py backend/app/records/apply.py backend/tests/test_teamspaces.py docs/agent_dev_log/YYYY-MM-DD.md` → `feat: 팀스페이스 멤버 규칙 보강과 사이드바 맞추기`

### Task 7: 페이지를 팀스페이스로 바꾸기와 기본 팀스페이스

**Files:**
- Create: `backend/app/members/teams.py`
- Modify: `backend/app/main.py`
- Test: `backend/tests/test_team_actions.py`

**Interfaces:**
- Consumes: `apply.apply_transactions`, Task 6 사이드바 맞추기(다른 멤버의 `joined_teams`는 이것이 처리한다), Task 1 `ServerWrite`·`space_view_of`, Task 2 `require_admin`·`member_ids`, `permissions.effective_role`, `richtext.to_plain_text`
- Produces:
  - `async def team_of_page(lookup: Lookup, page: dict) -> dict | None` — 원본 `teamspaces.ts` `teamOfPage`: 페이지 부모(`parent_table == "block"`)만 따라 200단계, `team`에 닿으면 그 팀
  - RPC `createTeamFromPage {pageId}` → `{"teamId", "members": int}` (원본 `teamspaces.ts`): 없거나 죽은 블록 404 `페이지를 찾을 수 없습니다.`, `type != "page"` 400 `페이지만 팀스페이스로 바꿀 수 있습니다.`, 페이지 역할이 `editor`가 아니면 403 `이 페이지에 대한 전체 권한이 필요합니다.`, 팀 안이 아니면 400 `팀스페이스 안에 있는 페이지만 팀스페이스로 바꿀 수 있습니다.`, 팀 소유자도 관리자도 아니면 403 `팀스페이스 소유자만 페이지를 팀스페이스로 바꿀 수 있습니다.`, `limit_team_creation`이고 소유자가 아니면 403 `이 워크스페이스에서는 팀스페이스를 만들 수 없습니다.`. 멤버: 행위자 `owner` + 그 페이지를 열 수 있는 워크스페이스 멤버(최대 2000) `member`. 팀 이름은 제목에서 `‣`·`⁍`를 지우고 다듬은 값 100자(비면 `제목 없음`), 설정 `type`·`default_page_role`은 원래 팀 것. 원본과 같은 연산(팀 `set`, 원래 부모에서 `listRemove`, 페이지 부모 변경, 행위자 `joined_teams` `listAfter`)을 행위자 권한으로 `apply_transactions`에 넣는다(별도 서버 쓰기 없음).
  - RPC `setDefaultTeams {spaceId, teamIds}` → `{"recordMap"}` (원본 `workspace.ts`): `require_admin`. 같은 공간의 살아 있고 보관되지 않은 팀만, 하나도 없으면 400 `기본 팀스페이스를 하나 이상 고르세요.`. `ServerWrite`로 space `default_team_ids` 저장, 새로 기본이 된 팀마다 모든 멤버를 `member`로 넣고 `settings.type = "open"`, 모든 멤버의 `joined_teams`에 추가.

- [ ] **Step 1: 실패하는 테스트 작성** — `test_team_actions.py`(u2를 `editor` 멤버로 넣으면 기본 팀 멤버가 된다):
  - `test_create_team_from_page`: u1이 `applyChanges`로 팀 홈 아래 하위 페이지 P(제목 `영업 자료`)를 만든 뒤 호출 → 200 `{"teamId", "members": 2}`. 새 팀 이름 `영업 자료`, `team_pages == [P]`, 멤버 u1 `owner`·u2 `member`. P의 `parent_table == "team"`·`parent_id == 새 팀`, 팀 홈 `content`에 P 없음, u2 `joined_teams`에 새 팀
  - `test_create_team_from_page_rules`: u2(팀 소유자 아님) → 403, u1 개인 환영 페이지 → 400, 텍스트 블록 → 400, 없는 ID → 404. u1이 u3을 `membership_admin`으로 넣고 `limit_team_creation = True` → u3이 팀 소유자가 아닌 팀의 페이지로 시도 → 403
  - `test_set_default_teams`: u1이 closed 팀 T를 만들고 `setDefaultTeams [T]` → space `default_team_ids == [T]`, T 멤버에 u2, T `settings.type == "open"`, u2 `joined_teams`에 T. 그 뒤 초대한 u3도 T 멤버가 됨
  - `test_set_default_teams_rules`: u2(`editor`) → 403, 빈 목록·다른 공간 팀 ID → 400 `기본 팀스페이스를 하나 이상 고르세요.`, `membership_admin` → 200
- [ ] **Step 2: 실패 확인** — `uv run --directory backend python -m pytest -q -p no:cacheprovider tests/test_team_actions.py` → FAIL
- [ ] **Step 3: 구현**
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 전체 백엔드 테스트 PASS
- [ ] **Step 5: 커밋** — 개발 로그 갱신, 승인 후 `git add backend/app/members/teams.py backend/app/main.py backend/tests/test_team_actions.py docs/agent_dev_log/YYYY-MM-DD.md` → `feat: 페이지를 팀스페이스로 바꾸기와 기본 팀스페이스`

### Task 8: 팀스페이스 초대 링크

**Files:**
- Create: `backend/alembic/versions/0003_team_invite_links.py`
- Create: `backend/app/members/team_invite.py`
- Modify: `backend/app/main.py`
- Test: `backend/tests/test_team_invite_link.py`

**Interfaces:**
- Consumes: Task 1 `ServerWrite`·`space_view_of`, `permissions.is_space_admin`·`is_space_member`, `RecordMapBuilder`
- Produces:
  - 테이블(Alembic `0003`, down_revision `0002`; SQLAlchemy Core `Table`은 `team_invite.py`에 두고 `Base.metadata`에 등록): `team_invite_links(team_id text PK, code text not null unique, created_by text null, created_time bigint not null)`. 코드를 팀 레코드에 두지 않는 이유: 팀 레코드는 모든 멤버에게 가지만 링크는 초대할 수 있는 사람만 봐야 한다(원본과 같음).
  - `def can_invite_to_team(team: dict, space: dict | None, user_id: str) -> bool` — 원본 `membership.ts` `canInviteToTeam`(제한 멤버 줄은 뺀다): 워크스페이스 멤버이고, 관리자거나, 팀 소유자거나, 팀 멤버이면서 (open이거나 `invite_access != "owners"`)
  - `async def invite_code_of(db, team_id: str, create_by: str | None) -> str | None` — 없고 `create_by`가 있으면 `secrets.token_urlsafe(18)`로 만든다(레코드가 아니라 이 테이블에 쓰므로 `ServerWrite` 없이 쓰고, 부른 RPC가 커밋한다)
  - `async def team_of_code(db, code: Any) -> dict | None` — `^[\w-]{10,64}$`가 아니면 `None`
  - `async def invite_state(db, team: dict | None, user_id: str) -> tuple[str, dict | None]` — `invalid`(팀 없음·죽음·보관·공간 없음), `disabled`(`settings.invite_link_enabled is False`), `member`, `join`(워크스페이스 멤버), `no_access`(그 밖: 워크스페이스 멤버가 아닌 사람은 모두 이것 [제안])
  - `async def add_to_team(w: ServerWrite, team: dict, user_id: str) -> None` — 원본 `addToTeam`: 최신 팀을 다시 읽어 멤버가 아니면 `member`로 추가, 그 사람 `joined_teams`에 없으면 추가
  - RPC (원본 응답 모양):
    - `getTeamInviteLink {teamId}` → `{"enabled", "code", "path"}`: 팀이 없거나 워크스페이스 멤버가 아니면 404 `팀스페이스를 찾을 수 없습니다.`, 초대할 수 없으면 403 `멤버를 초대할 수 있는 사람만 초대 링크를 볼 수 있습니다.`, 꺼져 있으면 `{"enabled": False, "code": None, "path": None}`, 아니면 `path = f"/team-invite/{code}"`
    - `resetTeamInviteLink {teamId}` → 같은 모양: 팀 소유자·관리자만(403 `팀스페이스 소유자만 초대 링크를 재설정할 수 있습니다.`), 이전 행을 지우고 새로 만든다
    - `getTeamInvite {code}` → `invalid`·`disabled`면 `{"state"}`만, 그 밖은 `{"state", "requested": False, "team": {"id", "name", "icon", "type", "memberCount"}, "space": {"id", "name", "icon", "domain"}}`
    - `joinTeamByInviteLink {code}` → `{"teamId", "spaceId", "domain", "recordMap"}`(팀과 본인 space_view): `invalid` 404 `초대 링크가 올바르지 않습니다. 워크스페이스 관리자에게 새 링크를 요청하세요.`, `disabled` 403 `초대 링크가 꺼져 있습니다. 관리자에게 직접 초대를 요청하세요.`, `join`·`member`가 아니면 403 `이 링크로는 팀스페이스에 참여할 수 없습니다.`, `join`이면 `add_to_team`
    - `requestMembershipByTeamInvite {code, message}`: `invalid` 404, `disabled` 403(위 문구), `member`·`join`이면 `{"requested": False, "member": True}`, 그 밖은 403 `워크스페이스 멤버만 팀스페이스 초대 링크로 참여할 수 있습니다. 워크스페이스 관리자에게 멤버 추가를 요청하세요.`

- [ ] **Step 1: 실패하는 테스트 작성** — `test_team_invite_link.py`(u1 소유 팀 T, u2는 T 멤버, u3은 워크스페이스 멤버지만 T 밖, u4는 비멤버):
  - `test_migration_creates_team_invite_links(test_database_url_env)`: `test_migrations.py`처럼 `python -m alembic upgrade head` 후 `sqlalchemy.inspect`로 `team_invite_links` 테이블이 있고, `downgrade base`가 성공
  - `test_get_team_invite_link_creates_once`: u1 → `enabled is True`, `path == f"/team-invite/{code}"`. 다시 불러도 같은 코드, 테이블 행 1개
  - `test_invite_link_hidden_from_non_inviters`: T를 `{"type": "closed", "invite_access": "owners"}`로 → u2 403, u3 403, u4 404
  - `test_reset_team_invite_link`: u1 재설정 → 코드가 바뀌고, 이전 코드 `getTeamInvite` → `{"state": "invalid"}`. u2(소유자 아님) 재설정 → 403
  - `test_get_team_invite_states`: u3 → `state == "join"`이고 `team`·`space` 키가 원본 모양, u1 → `member`, u4 → `no_access`. T `settings.invite_link_enabled = False` → `{"state": "disabled"}`
  - `test_join_team_by_invite_link`: u3 참여 → T 멤버에 u3 `member`, u3 `joined_teams`에 T, 응답 `recordMap`에 T와 u3 space_view
  - `test_team_link_refused_for_outsiders`: u4 `joinTeamByInviteLink` → 403 `이 링크로는 팀스페이스에 참여할 수 없습니다.`, `requestMembershipByTeamInvite` → 403(메시지에 `워크스페이스 멤버만`), 형식이 틀린 코드 → 404
- [ ] **Step 2: 실패 확인** — `uv run --directory backend python -m pytest -q -p no:cacheprovider tests/test_team_invite_link.py` → FAIL
- [ ] **Step 3: 구현** — 마이그레이션, 테이블, RPC
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 전체 백엔드 테스트 PASS. 개발 DB에도 `uv run --directory backend python -m alembic upgrade head`(현재 0002 → 0003)
- [ ] **Step 5: 커밋** — 개발 로그 갱신, 승인 후 `git add backend/alembic/versions/0003_team_invite_links.py backend/app/members/team_invite.py backend/app/main.py backend/tests/test_team_invite_link.py docs/agent_dev_log/YYYY-MM-DD.md` → `feat: 팀스페이스 초대 링크`

### Task 9: 권한 그룹 만들기·고치기·지우기

**Files:**
- Create: `backend/app/members/groups.py`
- Modify: `backend/app/main.py`
- Test: `backend/tests/test_groups.py`

**Interfaces:**
- Consumes: Task 1 `ServerWrite`, Task 2 `load_space`·`require_member`·`member_ids`
- Produces (원본 `workspace.ts`, 그룹은 `space.settings.groups`의 `{id, name, member_ids, owner_ids, created_time, created_by_id}`):
  - RPC `createGroup {spaceId, name, memberIds}` → `{"group", "recordMap"}`: 멤버만(403 `이 워크스페이스의 멤버가 아닙니다.`), `restrict_group_creation`이 참이고 관리자가 아니면 403 `워크스페이스 소유자와 멤버 관리자만 권한 그룹을 추가할 수 있습니다.`, 이름을 다듬어 100자, 비면 400 `그룹 이름을 입력하세요.`, `member_ids`는 워크스페이스 멤버만, `owner_ids == [행위자]`
  - RPC `updateGroup {spaceId, groupId, name?, memberIds?, ownerIds?}` → `{"group", "recordMap"}`: 없으면 404 `그룹을 찾을 수 없습니다.`, 관리자도 그룹 소유자도 아니면 403 `그룹 소유자와 워크스페이스 관리자만 이 그룹을 관리할 수 있습니다.`, `ownerIds`는 (워크스페이스 멤버이면서 그룹 멤버) 또는 행위자 본인만(원본 필터 그대로)
  - RPC `deleteGroup {spaceId, groupId}` → `{"recordMap"}`: 같은 권한 규칙
  - 그룹으로 페이지 권한을 주는 것(`group_permission` 계산)은 "공유" 계획에서 한다.

- [ ] **Step 1: 실패하는 테스트 작성** — `test_groups.py`:
  - `test_create_group`: u2(`editor`)가 이름 `"  영업1팀  "`, `memberIds [u2, u4]` → `group.name == "영업1팀"`, `member_ids == [u2]`(u4는 비멤버라 빠짐), `owner_ids == [u2]`. 101자 이름 → 100자로 잘림
  - `test_create_group_rules`: 빈 이름 → 400 `그룹 이름을 입력하세요.`, u1이 `restrict_group_creation = True` → u2 403·u1 200, u4 → 403
  - `test_update_group_by_owner_or_admin`: u3(그룹 소유자 아님) → 403, u2(그룹 소유자) 이름 변경 → 200, u1(관리자) u3 추가 → 200, `ownerIds [u3, u4]` → `owner_ids`에 u4 없음
  - `test_delete_group`: u2 삭제 → `settings.groups`에서 빠짐, 없는 ID → 404
- [ ] **Step 2: 실패 확인** — `uv run --directory backend python -m pytest -q -p no:cacheprovider tests/test_groups.py` → FAIL
- [ ] **Step 3: 구현**
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 전체 백엔드 테스트 PASS
- [ ] **Step 5: 커밋** — 개발 로그 갱신, 승인 후 `git add backend/app/members/groups.py backend/app/main.py backend/tests/test_groups.py docs/agent_dev_log/YYYY-MM-DD.md` → `feat: 권한 그룹 만들기·고치기·지우기`

### Task 10: 사람 디렉터리·프로필·사람 검색

**Files:**
- Create: `backend/app/members/people.py`
- Modify: `backend/app/main.py`, `backend/app/records/permissions.py` (`team_visible_to`)
- Test: `backend/tests/test_people.py`

**Interfaces:**
- Consumes: `recordmap.UserVisibility`·`RecordMapBuilder`, `permissions.effective_role`·`is_space_admin`, `store.records`·`records_in_space`
- Produces (원본 `people.ts`):
  - `permissions.py`: `def team_visible_to(team: dict | None, space: dict | None, user_id: str | None) -> bool` — 원본 `shared/permissions.ts` `teamVisibleTo`(제한 멤버 줄은 뺀다)
  - `people.py`:
    - `async def role_in(db, space: dict, user_id: str) -> str` — `owner`·`membership_admin`·`member`(그 밖의 user_permission 역할)·`guest`(그 공간의 살아 있는 블록 `permissions`에 그 사람의 user_permission이 있음, JSONB `contains`)·`none`
    - `def effective_time_zone(settings: dict) -> str` — 원본 `notify.ts`: `time_zone_auto is False`이고 `time_zone`이 올바르면 그것, 다음 `device_time_zone`, 다음 `time_zone`, 아니면 `"UTC"`. 올바름 검사는 `zoneinfo.ZoneInfo`가 여는지로
    - `async def profile_of(lookup, space, viewer_id, user_id) -> dict | None` — `{"userId", "role", "teams": [{"id", "name", "icon", "owner"}], "timeZone", "title"}`. 팀은 그 사람이 멤버이고 보는 사람에게 `team_visible_to`인 살아 있고 보관되지 않은 것, `timeZone`은 게스트면 `None`, `title`은 `user_settings.settings.profile_title` 120자(없으면 `""`)
    - RPC `getPeopleDirectory {spaceId, query, includeGuests}` → `{"people", "recordMap"}`: 멤버가 아니면 404 `워크스페이스를 찾을 수 없습니다.`, `people_profiles_enabled`가 `False`이고 관리자가 아니면 `{"people": [], "disabled": True, "recordMap": {}}`. 검색어는 보는 사람에게 보이는 이름·이메일에만 맞춘다(`UserVisibility`). 정렬: owner, membership_admin, member, guest 다음 이름.
    - RPC `getPersonProfile {spaceId, userId, withActivity}` → `{"profile", "profilesEnabled", "hoverCardsEnabled", "activityEnabled", "recentPages", "collaborators", "recordMap"}`: 대상이 `none`이면 404 `사람을 찾을 수 없습니다.`. `withActivity`이고 프로필이 켜져 있으면 그 사람이 마지막으로 고친(`last_edited_by_id`) 페이지 중 보는 사람이 열 수 있는 것 최대 12개(`{"pageId", "editedTime"}`), `people_activity_enabled`가 `False`면 `recentPages`는 `[]`. `collaborators`는 활동 기록이 없으므로 항상 `[]`(기록 계획에서 채움).
    - RPC `searchPeople {spaceId, query, limit}` → `{"userIds", "recordMap"}`: 공간 멤버 중 보이는 이름·이메일의 단어가 검색어로 시작하거나 검색어를 포함하는 사람, 최대 `min(limit or 5, 20)`, 검색어가 비면 `{"userIds": [], "recordMap": {}}`

- [ ] **Step 1: 실패하는 테스트 작성** — `test_people.py`(u2 `membership_admin`, u3 `editor`, u4 비멤버):
  - `test_people_directory_lists_members_sorted`: 순서 u1(`owner`)·u2(`membership_admin`)·u3(`member`), 각 항목 키가 `userId, role, teams, timeZone, title`, `timeZone == "Asia/Seoul"`, `teams`에 기본 팀(`owner`는 u1만 참). `recordMap.lit_user`의 u3에 `email`
  - `test_directory_query_filters_name_or_email`: `"김"` → u2만, `"lee@"` → u3만
  - `test_directory_hides_guest_email`: u4에게 팀 홈 페이지 user_permission(`reader`)을 직접 저장 → `includeGuests: True`면 u4가 `role == "guest"`, `timeZone is None`으로 나오고 `recordMap` u4 `lit_user`에 `email` 없음. `includeGuests` 없으면 u4 없음. 검색어 `"park@"` → u4 안 나옴(보이지 않는 이메일로는 찾지 못함)
  - `test_profile_private_team_hidden`: u2만 멤버인 private 팀 P → u3이 본 u2 프로필 `teams`에 P 없음, u1(관리자)이 보면 있음
  - `test_profile_recent_pages`: u2가 `applyChanges`로 팀 홈 제목을 고침(`last_edited_by_id` u2) → u1이 `withActivity: True`로 보면 `recentPages[0].pageId == team_home`, `collaborators == []`. `people_activity_enabled = False` → `recentPages == []`
  - `test_search_people_members_only`: `"kim"` → `[u2]`, `"park"` → `[]`, 빈 검색어 → `[]`, `limit: 1`이면 1개
  - `test_people_requires_membership`: u4 → 404, 비로그인 → 401. `people_profiles_enabled = False` → u3은 `disabled: True`, u1은 목록을 받음
  - `test_profile_unknown_user_404`
- [ ] **Step 2: 실패 확인** — `uv run --directory backend python -m pytest -q -p no:cacheprovider tests/test_people.py` → FAIL
- [ ] **Step 3: 구현**
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 전체 백엔드 테스트 PASS
- [ ] **Step 5: 커밋** — 개발 로그 갱신, 승인 후 `git add backend/app/members/people.py backend/app/main.py backend/app/records/permissions.py backend/tests/test_people.py docs/agent_dev_log/YYYY-MM-DD.md` → `feat: 사람 디렉터리·프로필·사람 검색`

### Task 11: 결정과 맞지 않는 입구 숨기기와 임시 응답

**Files:**
- Modify: `backend/app/records/handlers.py` (임시 응답·거절)
- Modify: `backend/tests/test_pages.py` (`STUB_KEYS`)
- Test: `backend/tests/test_member_refusals.py`
- Create: `frontend/apps/web/src/features/settings/memberFeatures.ts`
- Modify: `frontend/apps/web/src/features/settings/sections/workspace.tsx`, `frontend/apps/web/src/features/settings/sections/people.tsx`, `frontend/apps/web/src/features/settings/searchIndex.ts`, `frontend/apps/web/src/features/auth/OnboardingPage.tsx`
- Test: `frontend/apps/web/src/features/settings/memberFeatures.test.ts`

**Interfaces:**
- Produces:
  - 백엔드 임시 응답(로그인 필요, 원본 키 모양): `getWorkspaceGuests` → `{"guests": [], "recordMap": {"__version__": 3}}`(공유 계획에서 실제 구현), `getMembershipRequestState` → `{"guest": False}`(공유 계획), `getMyAccessRequests` → `{"teamIds": [], "pageIds": []}`(댓글·알림 계획), `getJoinableWorkspaces` → `{"spaces": []}`(도메인 참여 안 함)
  - 백엔드 거절(403): `requestJoinTeam` → `닫힌 팀스페이스 참여 요청은 아직 지원하지 않습니다. 팀스페이스 소유자에게 추가를 부탁하세요.`, `joinWorkspace` → `이메일 도메인으로 워크스페이스에 참여하는 기능은 쓰지 않습니다. 워크스페이스 관리자에게 추가를 요청하세요.`
  - `memberFeatures.ts`: `export const DOMAIN_JOIN_ENABLED = false;`(허용 이메일 도메인), `export const TEMPORARY_MEMBERS_ENABLED = false;`(만료일 있는 멤버). AI처럼 코드는 지우지 않고 입구만 막는다.
  - `workspace.tsx` `GeneralSection`: `AllowedDomains`는 `DOMAIN_JOIN_ENABLED`일 때만
  - `searchIndex.ts`: `DOMAIN_JOIN_ENABLED`가 거짓이면 id가 `allowed-email-domains`로 시작하는 항목을 뺀다
  - `people.tsx`: 멤버 추가 창의 역할 `temporary` 선택지와 역할 메뉴의 "임시 멤버로 만들기/만료일 수정" 항목은 `TEMPORARY_MEMBERS_ENABLED`일 때만. 관리자용 멤버 추가 창의 입력란 아래에 안내 한 줄(문구 고정): `CoolNotion! 계정이 있는 사람만 추가할 수 있습니다. 계정이 없으면 시스템 관리자에게 발급을 요청하세요.`
  - `OnboardingPage.tsx` `sendInvites`: `inviteMembers`가 실패하면 서버 메시지를 토스트로 보여 주고 초대 단계에 남는다(지금은 오류를 잡지 않아 화면이 그대로 멈춘다)

- [ ] **Step 1: 실패하는 테스트 작성**
  - `test_pages.py` `STUB_KEYS`에 `"getWorkspaceGuests": {"guests", "recordMap"}`, `"getMembershipRequestState": {"guest"}`, `"getMyAccessRequests": {"teamIds", "pageIds"}`, `"getJoinableWorkspaces": {"spaces"}` 추가(로그인 필요 테스트도 자동으로 따라온다)
  - `test_member_refusals.py`: `test_request_join_team_refused`(403, 메시지에 `팀스페이스 소유자`), `test_join_workspace_refused`(403, 메시지에 `워크스페이스 관리자`), 둘 다 비로그인 401
  - `memberFeatures.test.ts`(`features/ai/enabled.test.ts`처럼 `matchMedia` 스텁 뒤 불러오고, 소스는 `import.meta.glob(... '?raw')`로 읽는다): 두 값이 `false`. `searchSettings('auto join', () => true)`에 id가 `allowed-email-domains`로 시작하는 결과가 없다. `sections/workspace.tsx`가 `DOMAIN_JOIN_ENABLED`를, `sections/people.tsx`가 `TEMPORARY_MEMBERS_ENABLED`를 참조하고 안내 문구를 담고 있다. `OnboardingPage.tsx`의 `sendInvites` 본문에 `catch`가 있다
- [ ] **Step 2: 실패 확인** — `uv run --directory backend python -m pytest -q -p no:cacheprovider tests/test_pages.py tests/test_member_refusals.py`, `pnpm --dir frontend/apps/web test` → FAIL
- [ ] **Step 3: 구현**
- [ ] **Step 4: 통과 확인** — 전체 백엔드 테스트, 화면 테스트, `pnpm --dir frontend/apps/web typecheck` 모두 PASS
- [ ] **Step 5: 커밋** — 개발 로그 갱신, 승인 후 `git add backend/app/records/handlers.py backend/tests/test_pages.py backend/tests/test_member_refusals.py frontend/apps/web/src/features/settings/memberFeatures.ts frontend/apps/web/src/features/settings/memberFeatures.test.ts frontend/apps/web/src/features/settings/sections/workspace.tsx frontend/apps/web/src/features/settings/sections/people.tsx frontend/apps/web/src/features/settings/searchIndex.ts frontend/apps/web/src/features/auth/OnboardingPage.tsx docs/agent_dev_log/YYYY-MM-DD.md` → `feat: 도메인 참여·임시 멤버 입구 숨김과 임시 응답`

### Task 12: 브라우저로 두 계정 확인과 기록

**Files:**
- Modify: `docs/agent_dev_log/<작업한 날짜>.md`
- (확인 중 문제가 나오면 해당 Task로 돌아가 테스트부터 추가해 고친다)

진행자가 직접 한다. 개발 DB를 `0003`까지 올리고(`uv run --directory backend python -m alembic upgrade head`), `.claude/launch.json`의 `api`·`web`으로 띄워 `localhost:5173`에서 본다(3001은 빌드본이라 `pnpm build` 전에는 바뀐 화면이 없다). 쿠키를 나누려고 관리자 `admin@example.com`은 `localhost:5173`, 홍길동 `hong@example.com`은 `127.0.0.1:5173`, 김철수 `kim@example.com`은 시크릿 창(또는 로그아웃 후 로그인)을 쓴다. 비밀번호는 `backend/.env`의 `SAMPLE_USER_PASSWORD`. 이 PC 개발 DB에서는 홍길동이 이미 관리자 워크스페이스의 멤버다(11-30 로그).

- [ ] **Step 1: 워크스페이스 멤버**
  - [ ] 관리자: 설정 > 사람에 관리자·홍길동이 보이고, 각 행의 팀·역할이 맞다
  - [ ] 멤버 추가에 `nobody@example.com`을 넣으면 `등록되지 않은 이메일입니다: nobody@example.com`이 나오고 아무도 추가되지 않는다. 입력란 아래에 계정 안내 문구가 보인다
  - [ ] 김철수를 추가하면 목록에 바로 보이고, 김철수 창을 새로고침하면 워크스페이스와 팀 `일반`이 사이드바에 있다. 홍길동 창의 사람 목록에도 김철수 이름이 보인다
  - [ ] 김철수를 멤버 관리자로 바꾸면 김철수 화면에서 설정 > 요청이 보인다. 홍길동(멤버)은 역할 메뉴를 열 수 없다
  - [ ] 관리자가 자신을 멤버로 바꾸려 하면(소유자 한 명) 거절 문구가 나온다
- [ ] **Step 2: 요청과 초대 링크**
  - [ ] 홍길동이 멤버 추가에서 요청을 보내면 관리자 설정 > 요청에 보이고, 승인하면 그 사람이 멤버가 된다. 홍길동 화면의 space 레코드에는 요청 목록이 없다(개발자 도구 `records.get('space', …)`로 확인)
  - [ ] 관리자가 김철수를 내보낸 뒤, 초대 링크를 복사해 김철수 창에서 열면 다시 멤버가 된다. 링크를 재설정하면 이전 링크는 안내 문구와 함께 거절된다
- [ ] **Step 3: 팀스페이스**
  - [ ] 관리자가 팀스페이스(공개)를 만들고 팀 설정 > 멤버에서 홍길동을 추가하면 홍길동 사이드바에 1초 안에 나타나고, 빼면 사라진다
  - [ ] 공개 팀의 일반 멤버 홍길동이 다른 멤버를 팀에 추가할 수 있다. 팀 설정·소유자 변경은 거절된다
  - [ ] 팀 초대 링크를 복사해 팀 밖 멤버가 열면 참여할 수 있다. 닫힌 팀의 "요청"은 안내 문구가 나온다
  - [ ] 팀 안 페이지의 "팀스페이스로 바꾸기"가 되고, 그 페이지를 볼 수 있던 사람의 사이드바에 새 팀이 생긴다
  - [ ] 설정 > 팀스페이스 > 기본 팀스페이스를 바꾸면 모든 멤버 사이드바에 들어간다. "팀스페이스 생성을 소유자로 제한"을 켜면 홍길동이 팀을 만들 수 없다
- [ ] **Step 4: 그룹·사람**
  - [ ] 설정 > 사람 > 그룹에서 그룹 만들기·이름 바꾸기·멤버 추가·삭제가 된다
  - [ ] `/<도메인>/people` 사람 디렉터리, 이름 위 호버 카드, 검색 창(Ctrl + P)의 사람 결과가 나온다
- [ ] **Step 5: 내보내기·나가기·숨김**
  - [ ] 김철수를 내보내면 김철수 창의 사이드바가 닫히고(새로고침 뒤 워크스페이스 없음), 그 뒤 김철수 화면에서는 관리자 이메일이 보이지 않는다
  - [ ] 홍길동이 설정 > 일반 > 워크스페이스 나가기를 할 수 있다
  - [ ] 설정 > 일반에 허용 이메일 도메인이 없고, 설정 검색에도 안 나온다. 역할 메뉴와 멤버 추가 창에 임시 멤버가 없다
  - [ ] (온보딩을 아직 안 한 계정이 있으면) 온보딩 초대 단계에 없는 이메일을 넣으면 안내가 나오고 그 단계에 남는다
- [ ] **Step 6: 결과 기록** — 개발 로그에 확인 결과(되는 것, 안 되는 것, 미검증), 남은 일(아래 "다른 계획으로 넘긴 것")을 적는다
- [ ] **Step 7: 커밋** — 승인 후 `git add docs/agent_dev_log/YYYY-MM-DD.md` → `docs: 초대·멤버 관리 확인 결과 기록`

---

## 다른 계획으로 넘긴 것

- **공유:** `getWorkspaceGuests`(실제 목록), `removeGuest`, `upgradeGuests`, `getMembershipRequestState`(실제), `requestWorkspaceMembership`, `requestGuestInvite`, `requestRestrictedMemberAccess`, `getPageAccessState`, `requestPageAccess`, `decideAccessRequest`(페이지·게스트 초대), `getWorkspaceRequests`(게스트 초대 요청), `getAccessRequest`, `invitePagePermissions`, `getPublicPages`, 그룹 권한(`group_permission`) 계산, 게스트·공개 링크를 공간 설정으로 서버가 막기(11-28 보류 항목). 페이지에 사람을 넣을 때도 0.2 결정대로 기존 계정만.
- **댓글·알림:** 멤버 추가 요청이 들어오면 관리자 받은 편지함 알림(`notifyWorkspaceRequest`), 승인·거절 결과 알림, 받은 편지함에서 승인(`rows.tsx` → `resolveMemberRequest`), 닫힌 팀 참여 요청 `requestJoinTeam`·`getMyAccessRequests`(실제)·`decideAccessRequest`(`team_join`)와 그 요청 저장(원본 `access_requests` 테이블).
- **기록·휴지통:** 감사 기록(`audit`) 전부, 최근에 나간 사람과 개인 페이지 넘기기(`getRecentlyLeft`, `transferPrivatePages`), 프로필의 자주 함께 일하는 사람(`collaborators`, 원본 `activity` 테이블).
- **업로드:** 사용자 정의 이모지(`addCustomEmoji` 등).
- **배포:** 요청 횟수 제한(원본 `hit()`: 초대 대상 조회, 팀 링크 조회, 요청), 11-28 보류 항목(웹소켓 Origin, 64KB, 본문 크기).
- **계획 미정(사용자 판단 필요):** 워크스페이스 삭제(`deleteWorkspace`), 도메인 바꾸기(`checkSpaceDomain`, `setSpaceDomain`), 요금제(`changePlan`, `requestUpgrade`), 로그인 세션 관리(`logoutOtherSessions`, `revokeSession`). 멤버 관리가 아니라 워크스페이스 설정이라 이번 범위에서 뺐다. 지금 화면에서 누르면 `알 수 없는 요청입니다.`가 나온다.
- **하지 않음(0.2 결정과 맞지 않음):** 초대할 때 계정 만들기와 초대 메일, 허용 이메일 도메인(`setAllowedEmailDomains`, 실제 `getJoinableWorkspaces`·`joinWorkspace`, 가입 때 자동 참여), 팀 링크로 외부인이 멤버 요청(`requestMembershipByTeamInvite`의 요청 부분), 임시 멤버(`setMemberExpiration`과 만료 작업), 제한 멤버(`restricted_member`).
