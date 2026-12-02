// Block type metadata shared by client and server.
import type { BlockType } from './records.ts';

/** Blocks whose `properties.title` is edited inline as rich text. */
export const TEXT_BLOCKS = new Set<BlockType>([
  'text', 'header', 'sub_header', 'sub_sub_header', 'header_4', 'bulleted_list', 'numbered_list',
  'to_do', 'toggle', 'quote', 'callout', 'code',
]);

/** Blocks that render their `content` children nested under them in the editor. */
export const NESTING_BLOCKS = new Set<BlockType>([
  'text', 'bulleted_list', 'numbered_list', 'to_do', 'toggle', 'quote', 'callout',
  'header', 'sub_header', 'sub_sub_header', 'header_4', // only when format.toggleable
  'column_list', 'column', 'table', 'transclusion_container', 'tabs', 'tab',
]);

export const PAGE_LIKE = new Set<BlockType>(['page', 'collection_view_page']);

export const HEADING_TYPES = new Set<BlockType>(['header', 'sub_header', 'sub_sub_header', 'header_4']);

export const LIST_TYPES = new Set<BlockType>(['bulleted_list', 'numbered_list', 'to_do', 'toggle']);

export const BLOCK_LABELS: Partial<Record<BlockType, string>> = {
  page: '페이지',
  text: '텍스트',
  header: '제목 1',
  sub_header: '제목 2',
  sub_sub_header: '제목 3',
  header_4: '제목 4',
  bulleted_list: '글머리 기호 목록',
  numbered_list: '번호 매기기 목록',
  to_do: '할 일 목록',
  toggle: '토글 목록',
  quote: '인용',
  callout: '콜아웃',
  divider: '구분선',
  code: '코드',
  equation: '수학 공식 블록',
  table: '표',
  column_list: '열',
  image: '이미지',
  video: '동영상',
  audio: '오디오',
  file: '파일',
  pdf: 'PDF',
  bookmark: '웹 북마크',
  embed: '임베드',
  table_of_contents: '목차',
  breadcrumb: '이동 경로',
  button: '버튼',
  tabs: '탭',
  transclusion_container: '동기화 블록',
  collection_view: '데이터베이스',
  collection_view_page: '데이터베이스',
  link_to_page: '페이지 링크',
  alias: '페이지 링크',
  tab: '탭',
  html: 'HTML',
  transclusion_reference: '동기화 블록',
  meeting_notes: 'AI 회의록',
  transcription: 'AI 회의록',
  ai_block: 'AI 블록',
  abstract: 'Abstract', codepen: 'CodePen', deepnote: 'Deepnote', drive: 'Google Drive', excalidraw: 'Excalidraw', figma: 'Figma',
  framer: 'Framer', gist: 'GitHub Gist', hex: 'Hex', invision: 'Invision', loom: 'Loom', maps: 'Google Maps', miro: 'Miro',
  mixpanel: 'Mixpanel', replit: 'Replit', sketch: 'Sketch', tweet: 'X(트윗)', typeform: 'Typeform', whimsical: 'Whimsical',
};

/** Type a new sibling block gets when pressing Enter at the end of a block of `type`. */
export function typeAfterEnter(type: BlockType, toggleable?: boolean): BlockType {
  if (type === 'bulleted_list' || type === 'numbered_list' || type === 'to_do' || type === 'toggle') return type;
  if (HEADING_TYPES.has(type) && toggleable) return 'text';
  return 'text';
}

export function canHaveChildren(type: BlockType, toggleable?: boolean): boolean {
  if (HEADING_TYPES.has(type)) return !!toggleable;
  return NESTING_BLOCKS.has(type) || PAGE_LIKE.has(type);
}
