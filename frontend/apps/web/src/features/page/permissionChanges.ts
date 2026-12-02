// 업데이트 패널의 공유 변경 항목(서버 getPageUpdates의 kind: "permissions")을 글로 바꾼다.
// 원본에는 없는 항목이라(원본은 감사 기록에만 남김) 문구를 한국어로 직접 쓴다.

export interface PermissionChange {
  type: string;
  userId?: string;
  groupId?: string;
  teamId?: string;
  /** 그룹·팀스페이스 이름(서버가 보는 사람에게 보여도 될 때만 넣는다) */
  name?: string;
  before: string;
  after: string;
}

const ROLE: Record<string, string> = {
  editor: '전체 권한',
  read_and_write: '편집 가능',
  content_only_editor: '내용 편집 가능',
  comment_only: '댓글 가능',
  reader: '보기 가능',
  none: '접근 권한 없음',
};

export function permissionRoleLabel(role: string): string {
  return ROLE[role] ?? role;
}

/** 바뀐 대상의 이름: 사람은 `userName`으로, 그룹·팀스페이스는 서버가 준 이름(없으면 일반 이름). */
export function permissionTarget(c: PermissionChange, userName: (id: string) => string): string {
  if (c.type === 'user_permission' && c.userId) return userName(c.userId);
  if (c.type === 'group_permission') return c.name ? `그룹 ${c.name}` : '그룹';
  if (c.type === 'team_permission') return c.name ? `팀스페이스 ${c.name}` : '팀스페이스';
  if (c.type === 'space_permission') return '워크스페이스 멤버 전체';
  return '알 수 없는 대상';
}

/** 한 줄: "김철수: 접근 권한 없음 → 보기 가능" */
export function permissionChangeText(c: PermissionChange, userName: (id: string) => string): string {
  return `${permissionTarget(c, userName)}: ${permissionRoleLabel(c.before)} → ${permissionRoleLabel(c.after)}`;
}

/** 상위 페이지 권한 상속 끊기·되살리기 문구(바뀌지 않았으면 null). */
export function unlinkedText(unlinked: boolean | undefined): string | null {
  if (unlinked === undefined) return null;
  return unlinked ? '상위 페이지의 권한 상속을 끊었습니다' : '상위 페이지의 권한 상속을 되살렸습니다';
}
