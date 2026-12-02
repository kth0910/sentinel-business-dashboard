// 편집기 화면에 보이는 색·블록 이름(한국어). 공용 패키지의 COLOR_LABELS·BLOCK_LABELS는 영어 원본 그대로 두고
// (다른 곳에서 값으로도 쓰임) 편집기 화면만 이 표를 거쳐 보여 준다.
import type { ColorName } from '@nc/shared/colors.ts';
import { BLOCK_LABELS } from '@nc/shared/blocks.ts';

export const COLOR_LABELS_KO: Record<ColorName, string> = {
  default: '기본', gray: '회색', brown: '갈색', orange: '주황색', yellow: '노란색',
  green: '초록색', blue: '파란색', purple: '보라색', pink: '분홍색', red: '빨간색',
};

/** "빨간색 텍스트" / "빨간색 배경" */
export function colorTextLabel(c: ColorName): string {
  return `${COLOR_LABELS_KO[c] ?? c} 텍스트`;
}
export function colorBackgroundLabel(c: ColorName): string {
  return `${COLOR_LABELS_KO[c] ?? c} 배경`;
}

/** 블록 종류 이름(영어 원본 → 한국어). 표에 없는 이름(임베드 서비스 이름 등)은 원본 그대로. */
const BLOCK_KO: Record<string, string> = {
  Page: '페이지', Text: '텍스트', 'Heading 1': '제목 1', 'Heading 2': '제목 2', 'Heading 3': '제목 3', 'Heading 4': '제목 4',
  'Bulleted list': '글머리 기호 목록', 'Numbered list': '번호 매기기 목록', 'Task list': '할 일 목록', 'Toggle list': '토글 목록',
  Quote: '인용', Callout: '콜아웃', Divider: '구분선', Code: '코드', 'Block equation': '블록 수식', Table: '표', Columns: '열',
  Image: '이미지', Video: '동영상', Audio: '오디오', File: '파일', 'Web bookmark': '웹 북마크', Embed: '임베드',
  Contents: '목차', Breadcrumb: '이동 경로', Button: '버튼', Tabs: '탭', 'Mirrored block': '동기화 블록', Database: '데이터베이스',
  'Page link': '페이지 링크', 'AI meeting notes': 'AI 회의록', 'AI block': 'AI 블록',
};

export function blockLabelKo(type: string): string | undefined {
  const en = (BLOCK_LABELS as Record<string, string | undefined>)[type];
  return en === undefined ? undefined : BLOCK_KO[en] ?? en;
}
