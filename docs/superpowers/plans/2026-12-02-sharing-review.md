# 공유 최종 검토 (2026-12-02)

> 공유 계획 `2026-12-01-sharing.md`의 Task 1~9가 main에 들어온 뒤(`9b6743a`·`c494dc3`·`197899d`·`bbcf875`·`a5ae5ae`·`e3b58ea`·`ac14622`·`23c4e50`·`32e423d`·`4e7d2be`·`4b94dbc`·`997295a` 등) 한 마무리 검토다. 새 기능이 아니라 검토·수정이라 계획 대신 이 문서를 남긴다. 마이그레이션은 없다. Task 10(브라우저 확인)은 진행자가 병합 뒤에 한다 → 맨 끝 체크리스트.

**방법:** (1) Task 5(`32e423d`, 따로 검토받지 않음)를 계획 Task 5 명세와 원본 `apps/server/src/api/modules/sharing.ts`의 `restrictPageAccess`·`restoreInheritedAccess`와 한 줄씩 대조했다. (2) 계획의 "Review Focus" 항목을 코드에서 하나씩 확인했다. (3) 독립 검토 서브에이전트(opus)에 같은 범위를 맡겨, 공격 시나리오를 재현 테스트로 써 보게 했다(결론을 주지 않고 코드만 줌). 두 결과를 합쳐 아래에 적는다. 재현 테스트는 회귀 테스트 `backend/tests/test_sharing_attacks.py`로 남겼다.

**결과:** 고친 것 Critical 2·Important 4(2차 검토 2 포함)·Minor 1, 보류 6과 2차 Minor. 백엔드 테스트는 아래 "검증" 참고.

## 고친 것

### C1. 한 호출 안에서 조상을 잠깐 옮겨 편집 권한만으로 공유를 바꿈 (Critical, 고침)

- **재현:** P에 `read_and_write`만 가진 u2가 `applyChanges` 한 번에 ① P를 자기 개인 페이지 아래로 옮기고 ② 하위 C의 `permissions`(자기 `editor`)나 `permissions_unlinked`(소유자 u1을 내쫓고 공범에게 `editor`)를 쓰고 ③ P를 제자리로 되돌림 → 200.
- **원인:** guard의 연산별 판정(`TxGuard.role`)은 호출 중간 상태로 역할을 계산한다. ①로 P가 u2의 페이지 밑에 있는 동안 C의 역할이 `editor`가 되어 ②의 "전체 권한만" 검사를 통과하고, `finalize`의 `move_raises_role_problem`은 **옮긴 블록(P)의 최종 역할**만 보므로(③으로 제자리) 통과한다. 계획 결정의 "옮긴 블록 하나만 비교하면 된다"는 최종 상태에서만 맞는 말이었다. 같은 길로 `type`(페이지 → 본문), 데이터베이스 `permission_rules`·잠금처럼 `editor`를 요구하는 모든 판정이 뚫린다.
- **고침:** `guard.TxGuard.role`은 이번 호출에서 블록이나 데이터 소스를 옮겼으면(`self.moved`), 이번 호출에서 만들지 않은 블록에 대해 **저장된 상태의 역할을 넘지 않는 값**을 돌려준다(`stored_role`, 저장된 상태 Lookup은 호출마다 하나). 옮겨서 역할이 올라가는 것 자체는 지금처럼 `finalize`의 `move_raises_role_problem`이 보는데, 이 검사만 호출 안 역할 그대로인 새 `call_role`을 쓴다. 옮김이 없는 호출은 예전과 같다(추가 질의 없음).
- **회귀 테스트:** `test_incall_move_then_share_child`, `test_incall_move_then_unlink_locks_owner_out`. 막지 않아야 하는 것: `test_incall_move_keeps_legit_edits`(원래 `editor`면 옮기면서 공유 바꾸기, 편집 권한자가 본문 블록을 자기 페이지로 옮기며 글자 고치기).

### C2. 같은 방법으로 데이터베이스 행 전체의 전체 권한 얻기 (Critical, 고침)

- **재현:** u2(`read_and_write`)가 한 호출에 데이터베이스 블록 D를 자기 페이지로 옮기고, D의 collection `parent_id`를 자기 페이지로 바꾸고, D를 되돌림 → 모든 행이 u2 페이지에서 상속해 `editor`.
- **원인:** `dbaccess.database_update_decision`의 데이터 소스 옮기기 검사(`editor`만)가 호출 중간 역할을 썼고, `finalize`의 옮기기 검사는 `block`만 본다.
- **고침:** C1과 같은 수정으로 막힌다(데이터 소스 이동도 `self.moved`에 들어가고, 뒤 연산의 역할은 저장된 역할을 넘지 않음). 데이터 소스만 옮기는 호출은 이미 `editor`만 가능하다.
- **회귀 테스트:** `test_incall_move_reparents_collection`.

### I2. 팀 페이지를 한 호출 안에서 잠깐 빼서 게스트 넣기 (Important, 한 호출 쪽만 고침)

- **재현:** 팀 `settings.disable_guests: True`. 팀 멤버 u2(`editor`, 소유자 아님)가 한 호출에 팀 페이지 X를 개인 페이지로 옮기고, 게스트 u4를 넣고, X를 팀으로 되돌림 → 200.
- **원인:** `policy.permission_change_problem`의 `team_of_block`이 호출 중간 상태를 본다(u2는 원래 `editor`라 C1 수정과 무관).
- **고침:** 게스트 정책은 호출 안의 팀과 **저장된 상태의 팀을 모두** 보고 하나라도 막으면 거절한다.
- **회귀 테스트:** `test_guest_policy_incall_move_out_of_team`. 여러 호출로 나누는 쪽은 아래 보류 B2.

### I3. `restrictPageAccess`(Task 5)가 "지금 접근을 복사"하면서 지금보다 넓힘 (Important, 고침)

Task 5 대조에서 나온 것. 원본도 같은 동작이지만 원본에 없는 팀 역할 `none`을 다루는 방식은 우리 포팅에서 더 나빠졌다.

1. **중간 조상이 이미 끊긴 경우:** 복사는 끊긴 조상에서 멈추지만 `root = chain[-1]`이 맨 위 뿌리를 가리켜, 팀·워크스페이스 기본 권한을 더했다. 팀 홈 → A(끊김, u1만) → X에서 u1이 X를 끊으면 팀 멤버 u3이 `none` → `editor`.
2. **이미 끊긴 페이지에서 사람을 빼는 경우:** 같은 원인. `removeUserId` 하나만 보내도 팀 권한·`space_permission`이 다시 들어갔다.
3. **팀 설정 역할이 `none`:** 팀 설정 화면은 "워크스페이스의 모든 사람" 역할로 `none`을 고를 수 있다(`teamspaces.tsx` `withNone`). `_page_role`이 `none`을 기본값(`read_and_write`·`editor`)으로 바꿔 복사해, 팀 밖 멤버 전원이 접근을 얻었다.
4. **보관된 팀:** `archived_by`를 보지 않아, 보관된 open 팀의 하위 페이지를 끊으면 팀 밖 멤버가 접근을 얻었다(역할 계산 `team_page_role`은 막음).

- **고침:** `menu.restrict_page_access`가 끊긴 블록에서 멈췄으면 뿌리 기본 권한을 더하지 않는다. 팀 역할은 `team_page_role`과 같은 규칙(`none`이면 넣지 않음, 모르는 값만 기본값, 보관된 팀·closed·private 팀은 `space_permission` 없음)으로 복사한다.
- **회귀 테스트:** `test_restrict_with_unlinked_middle_ancestor`, `test_restrict_again_on_unlinked_page_adds_team`, `test_restrict_team_roles_none`, `test_restrict_archived_team`. 기존 `test_unlink_sharing.py` 그대로 통과.

### 2차 검토(고친 코드를 독립 검토자가 다시 봄)

수정 diff를 같은 독립 검토자에게 다시 맡겨 우회·회귀를 찾게 했다. Critical 없음, 정상 흐름 회귀 없음(화면의 `moveBlocksIn`·`dropIntoContainer`·`dropPage`·`moveDataSource`·들여쓰기와 같은 연산으로 확인). Important 2개를 더 고쳤다.

- **I-A. 보관된 open 팀에 applyChanges로 스스로 들어가 팀 페이지 `editor` 얻기 (이번 diff 밖의 기존 문제, 고침).** `guard._check_team`의 스스로 들어가기 조건이 open 여부만 보고 `archived_by`·`alive`를 보지 않았다(`requestJoinTeam`은 거절). 조건에 보관·삭제 여부를 더했다. 회귀 테스트 `test_archived_open_team_self_join`.
- **I-B. 게스트를 넣고 같은 호출에서 게스트 금지 팀 아래로 옮기기 (고침).** 연산 때 검사는 그 시점·저장된 자리의 팀만 본다. `finalize`가 공유가 바뀐 기존 블록마다 저장된 목록 대비 새 게스트를 최종 자리의 팀으로 다시 본다(`policy.final_guest_problem`). 회귀 테스트 `test_guest_then_move_into_guest_off_team_one_call`. 막지 않아야 하는 것: `test_legit_move_to_private_with_permissions`, `test_legit_reorder_by_read_and_write`.
- 2차의 Minor(보류): 팀 기본 역할이 `content_only_editor`면 `restrictPageAccess`가 그대로 복사해 역할 계산(`team_page_role`은 editor로 봄)보다 좁아진다. 열린 팀에 한 호출 안에서 들어갔다 나가면 멤버십 흔적이 남지 않는다(권한은 정상 참여로도 얻으므로 감사 추적만의 문제). 옮기기가 있는 호출은 저장된 상태 역할을 한 번 더 계산한다(측정 안 함). 공간 직속·권한 목록 없는 페이지를 끊을 때 `space_permission editor`를 복사하는데, 지금 멤버 역할(owner·membership_admin·editor)에서는 같지만 다른 멤버 역할이 생기면 `space_role_for`와 맞춰야 한다. 미검증: 행 단위 규칙(사람 속성 등)이 역할을 주는 데이터베이스에서 내용 편집자가 행 값을 바꿔 호출 안 역할을 올리는 길.

### M1. 게스트에게 private 팀 이름 노출 (Minor, 고침)

- private 팀 페이지를 공유받은 게스트의 `getPageSharing` 응답 `generalAccess.teamName`(과 `unlinkedFrom`의 팀 이름)에 팀 이름이 실렸다(팀 레코드는 레코드 맵에서 빠지는데 이름만 감).
- **고침:** 보는 사람이 그 팀을 볼 수 없으면(`team_visible_to` 거짓) 팀 이름·아이콘을 빈 문자열로. **회귀 테스트:** `test_sharing_menu_private_team_name_to_guest`.

## Task 5 대조 결과 (`32e423d`)

계획 Task 5 명세와 원본 대비 위 I3 말고는 맞다.

- 맞는 것: 404/403 구분과 문구(`페이지를 찾을 수 없습니다.`, `전체 권한이 있는 사람만 공유를 바꿀 수 있습니다.`), 휴지통 페이지 404, 바꿀 것이 없는 이미 끊긴 페이지는 `{"unlinked": True, "recordMap": {}}`, 같은 대상은 높은 역할, 빼기·바꾸기(본인 제외, 있는 계정만, 그룹은 이미 있는 것만)·일반 접근, 보낸 사람은 늘 `editor`, `permissions_pre_unlink`는 처음 끊을 때의 자기 목록(이미 끊긴 페이지면 기존 값), 되살리기는 `pre_unlink`로 되돌리고 두 필드를 비움, 공개 링크 줄 뺌, 쓰기는 `apply_as_user`(guard 전체 검사)라 게스트 정책·공개 링크 거절이 되살리기에도 걸림(독립 검토 `test_blocked_restore_planted_guest`로 확인).
- 원본과 다른 점(의도): `restoreInheritedAccess`는 권한이 전혀 없으면 404(원본은 403), 휴지통 페이지 404. 게스트 금지일 때 화면에 이유를 보이려고 `restrictPageAccess`가 쓰기 전에 게스트 정책을 먼저 본다.

## Review Focus 항목별 확인

| 항목 | 결과 | 근거 |
|---|---|---|
| 옮겨서 권한 얻기(한 호출) | **뚫림 → 고침**(C1·C2) | 위 |
| 옮겨서 권한 얻기(여러 호출, 토글·숨긴 하위 페이지·type 바꾸기) | 막힘 | `test_move_cannot_raise_own_role`, `test_move_container_with_page`·`_with_hidden_page`, `test_page_type_change_needs_full_access` |
| `permissions_pre_unlink` 심기 | 막힘(기존 블록: 전체 권한만. 새 블록: 만든 사람이 전체 권한이고, 되살리기는 되살리는 사람 권한으로 guard를 다시 거침) | `test_pre_unlink_needs_full_access`, `test_blocked_restore_planted_guest` |
| 지운 그룹·떠난 그룹 멤버·게스트의 그룹 | 막힘(`_roles_from`이 공간 멤버이고 지금 있는 그룹일 때만) | `test_deleted_group_gives_nothing`, `test_group_permission_needs_membership`, `test_invite_group_skips_non_members` |
| 공개 링크 | 막힘(역할 계산이 무시, 새로 쓰기·넓히기 거절) | `test_public_permission_grants_nothing`, `test_public_permission_refused` |
| 게스트 정책 | 한 호출 우회 **고침**(I2·I-B), 여러 호출은 보류(B2) | `test_guest_policy`, `test_invite_guest_policy`, `test_guest_approve_policy` |
| 초대가 계정을 만들지 않음 | 막힘(`users_by_invitee`로 있는 계정만, `userIds`는 있는 `lit_user`만. `ensure_user_records`는 이미 있는 계정의 레코드만) | `test_invite_unknown` |
| 접근 요청 승인 권한 | 막힘(전체 권한만, 거절된 요청 재사용 불가, 요청자에게만) | `test_request_rules`, `test_blocked_request_approval_rules` |
| 게스트 빼기·올리기 | 막힘(관리자만, 멤버 대상 400, `pre_unlink`에서도 뺌 `4e7d2be`) | `test_remove_guest`, `test_blocked_guest_admin_rpcs` |
| 보이지 않아야 할 것 | 블록 제목·이메일은 막힘, private 팀 이름 **고침**(M1) | `test_sharing_model`, `test_groups_rows`, `test_guests_list` |
| `page_access_lost` 방송 | 막힘(사용자·페이지마다 한 번, 잃은 사람에게만, 그 뒤 `page`를 비움) | `test_access_lost_message`, `test_no_lost_message_when_allowed` |

## 보류 (경미하거나 설계 판단이 필요한 것)

- **B1. 공유를 끊은 새 페이지를 만들어 그 아래로 옮기기(여러 호출).** u2(`read_and_write`)가 자기 개인 페이지 아래에 `permissions_unlinked: True`, `[u2 read_and_write, u3 editor]`인 새 페이지 N을 만들고 C를 N 아래로 옮기면, u2 자신의 역할은 그대로라 통과하고 u1은 C를 잃고 u3은 전체 권한을 얻는다. 다만 이것은 "편집 권한자는 자기가 편집할 수 있는 곳으로 페이지를 옮길 수 있고, 접근은 새 자리를 따른다"는 노션 동작의 한 형태다(u3이 u2에게 `read_and_write`로 공유한 페이지로 옮겨도 같은 결과). 공유 계획 결정은 **옮긴 사람 자신의** 역할만 지킨다. 막으려면 "전체 권한이 없는 사람의 이동은 옮긴 페이지의 공유 결과가 넓어지지 않을 때만"으로 정책을 바꿔야 해서 사용자 확인이 필요하다. **→ 막음(2026-12-02 사용자 결정, `9a18538`).** 전체 권한이 없는 사람의 이동은 옮긴 페이지의 접근이 누구에게도(그룹·팀·워크스페이스 전체에 준 역할 포함) 넓어지지 않고 전체 권한자가 그 권한을 잃지 않을 때만 된다(`policy.move_problem`·`move_sharing_problem`, 정의·한계는 `2026-12-02-sharing-policy.md`). 테스트 `test_move_under_unlinked_page_widens_access`, `test_move_locks_owner_out`, `test_move_under_new_unlinked_page_one_call`, `test_move_under_empty_open_team_then_self_join`, `test_move_under_page_shared_with_own_empty_group`, 막지 않을 것 `test_legit_moves_without_full_access`, `test_legit_move_inside_team_by_read_and_write_member`.
- **B2. 팀 게스트 금지를 여러 호출로 피하기(한 호출판은 I2·I-B로 막음).** 팀 멤버(`editor`)가 팀 페이지를 개인 페이지로 옮기고(허용), 게스트를 넣고(공간은 허용), 다시 팀으로 옮기면(이동에는 게스트 검사 없음) 된다. 원본도 같은 길이 있는지는 미확인. 지금은 `disable_guests` 두 스위치를 화면에서 켤 수 없어(엔터프라이즈 전용 화면) 실제로 닿지 않는다. 켜게 되면 "게스트를 막는 팀으로 옮겨 들어갈 때 하위에 게스트 권한이 있으면 소유자만" 검사를 더한다. **→ 막음(`9a18538`).** 다른 팀·자리에서 게스트를 막은 곳으로 블록이나 데이터 소스를 옮겨 들일 때 자신이나 하위에 게스트 항목이 있으면 워크스페이스 소유자만(`policy.moved_guests_problem`, 같은 팀 안 이동은 보지 않음). 테스트 `test_guest_policy_multi_call_move_into_team`, `test_move_collection_with_guest_rows_into_guest_off_team`, 막지 않을 것 `test_legit_move_inside_guest_off_team`.
- **B3. 게스트 금지일 때 상속된 게스트가 있는 하위 페이지를 끊지 못함.** `restrictPageAccess`가 위에서 상속한 게스트 항목을 페이지로 복사하면, 그 페이지 자기 목록 기준으로는 "새 게스트"라 소유자가 아니면 403이다. 원본 `permissionChangeProblem`도 같다. B2와 같은 이유로 지금은 닿지 않는다. **→ 막음(`9a18538`).** 저장된 상태에서 이미 같거나 높은 역할로 상속받던 게스트를 목록에 옮겨 적는 것은 새 게스트가 아니다(`policy.added_guest_ids`, 공유 RPC 미리 검사는 `guests_blocked`). 접근이 없던 게스트를 넣거나 상속받던 게스트의 역할을 올리는 것은 여전히 소유자만. 테스트 `test_restrict_keeps_inherited_guest_when_guests_off`.
- **B4. `getPageAccessState`로 페이지 ID가 있는지 알 수 있음.** 로그인한 누구나 아무 ID의 `missing`/`no_access`를 구분하고 승인자가 있는지(`canRequest`) 안다. 원본과 같고 ID는 추측하기 어려운 UUID다. 요청 횟수 제한(원본 `hit()`)은 계획대로 옮기지 않아 접근 요청 알림을 반복해 보낼 수 있다(같은 대기 요청은 `already`로 합쳐짐) — 배포 계획의 요청 횟수 제한에서 다룬다.
- **B5. `upgradeGuests`가 게스트가 아닌 아무 기존 계정도 멤버로 넣음.** 관리자 전용이고 원본과 같다(관리자는 멤버 초대로도 같은 일을 할 수 있다).
- **B6. 데이터베이스 "만들기만 가능"(역할 `none` + `can_create_pages_in_collection`) 항목은 `restrictPageAccess`가 복사하지 않음.** 원본과 같다. 데이터베이스 페이지를 끊으면 그 사람은 만들기 권한을 잃는다.

## 함께 한 작은 일

- 검색 계획 Task 3에서 생략한 비교 단언: `tests/test_search_query.py` `test_page_ids_of`가 묶음 버전 `page_ids_of`의 각 답이 `pages.page_id_of`와 같은지 확인한다.
- 배포 안내: `deploy/deploy.sh` 머리 주석에 "앞단 프록시(nginx·HTTPS)를 두면 `Host` 헤더를 브라우저 주소 그대로 넘겨야 업로드·실시간 연결의 Origin 검사가 통과한다"와 nginx 설정 예.

## 검증

- 새 회귀 테스트 `test_sharing_attacks.py` 17개(고친 공격 11, 막지 않아야 하는 정상 흐름 3, 이미 막혀 있던 것 확인 3).
- 백엔드 전체: 기준 854개 → 871개 통과(임시 PostgreSQL 17 클러스터).
- 화면은 고치지 않았다.

## 진행자 브라우저 확인 체크리스트 (병합 뒤, 공유 계획 Task 10에 더해)

- [ ] 공유 계획 Task 10 Step 1~5 그대로(Publish 탭 없음, 초대·없는 아이디 안내, 역할 바꾸기·빼기 → 상대 화면 "접근 없음", 그룹 공유, 상속·끊기·되살리기, 접근·편집 요청, 게스트 배너·멤버 요청·빼기, "Move to" 거절)
- [ ] (I3) 팀스페이스 설정에서 "워크스페이스의 모든 사람" 역할을 "접근 없음"으로 바꾼 뒤, 팀 페이지의 하위 페이지에서 한 사람을 빼 끊기 → 팀 밖 멤버(홍길동)가 그 하위 페이지를 열 수 없다
- [ ] (I3) 끊은 페이지 아래 하위 페이지를 다시 끊어도 팀 멤버 전체·워크스페이스 전체가 사람 목록에 새로 생기지 않는다
- [ ] (C1) "Can edit"로 공유받은 홍길동이 평소처럼 하위 페이지를 같은 페이지 안에서 옮기고, 블록을 드래그해 자기 페이지로 옮기는 것은 그대로 된다(편집 권한자의 정상 이동이 막히지 않는지)
- [ ] (M1) private 팀스페이스 페이지를 게스트에게 공유하고 게스트 화면의 Share 메뉴 일반 접근 줄에 팀 이름이 보이지 않는다(빈 칸이라 문구가 어색하면 기록)
- [ ] 앞단 프록시를 둘 계획이면 `deploy/deploy.sh` 머리 주석대로 `Host`를 넘기고, 이미지 업로드와 실시간 반영이 되는지
