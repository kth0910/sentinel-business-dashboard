import { describe, expect, it } from 'vitest';
import { permissionChangeText, permissionRoleLabel, permissionTarget, unlinkedText } from './permissionChanges.ts';

const names = (id: string) => ({ u2: '김철수' } as Record<string, string>)[id] ?? '알 수 없는 사용자';

describe('공유 변경 항목 문구', () => {
  it('사람의 역할 변경', () => {
    expect(permissionChangeText({ type: 'user_permission', userId: 'u2', before: 'none', after: 'reader' }, names))
      .toBe('김철수: 접근 권한 없음 → 보기 가능');
  });

  it('그룹·팀스페이스·워크스페이스', () => {
    expect(permissionTarget({ type: 'group_permission', groupId: 'g1', name: '기획팀', before: 'none', after: 'editor' }, names)).toBe('그룹 기획팀');
    expect(permissionTarget({ type: 'group_permission', groupId: 'g1', before: 'none', after: 'editor' }, names)).toBe('그룹');
    expect(permissionTarget({ type: 'team_permission', teamId: 't1', name: '영업', before: 'reader', after: 'none' }, names)).toBe('팀스페이스 영업');
    expect(permissionTarget({ type: 'space_permission', before: 'read_and_write', after: 'none' }, names)).toBe('워크스페이스 멤버 전체');
  });

  it('역할 이름', () => {
    expect(permissionRoleLabel('editor')).toBe('전체 권한');
    expect(permissionRoleLabel('read_and_write')).toBe('편집 가능');
    expect(permissionRoleLabel('comment_only')).toBe('댓글 가능');
  });

  it('상속 끊기·되살리기', () => {
    expect(unlinkedText(true)).toBe('상위 페이지의 권한 상속을 끊었습니다');
    expect(unlinkedText(false)).toBe('상위 페이지의 권한 상속을 되살렸습니다');
    expect(unlinkedText(undefined)).toBeNull();
  });
});
