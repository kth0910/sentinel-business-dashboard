// Renders a page/record icon as stored in format.page_icon:
// emoji string, "lit-icon:<name>:<color>" (icon set) or an uploaded/external image URL.
import type { BlockRecord } from '@nc/shared/records.ts';
import { Icon } from '../../components/Icon.tsx';
import { colorToken } from '../../lib/colorToken.ts';

const EMOJI_FONT = '"Apple Color Emoji", "Segoe UI Emoji", NotoColorEmoji, "Noto Color Emoji", "Segoe UI Symbol", "Android Emoji", EmojiSymbols';

type InkMetrics = Pick<TextMetrics, 'width' | 'fontBoundingBoxAscent' | 'fontBoundingBoxDescent' | 'actualBoundingBoxAscent' | 'actualBoundingBoxDescent' | 'actualBoundingBoxLeft' | 'actualBoundingBoxRight'>;

/** 100px로 잰 글자에서, 그림(잉크)의 가운데가 line-height:1 글자 상자 가운데에서 벗어난 정도(글자 크기 대비 비율, [x, y]). */
export function inkShift(m: InkMetrics): [number, number] {
  const baseline = (100 - (m.fontBoundingBoxAscent + m.fontBoundingBoxDescent)) / 2 + m.fontBoundingBoxAscent;
  const dy = baseline + (m.actualBoundingBoxDescent - m.actualBoundingBoxAscent) / 2 - 50;
  const dx = (m.actualBoundingBoxRight - m.actualBoundingBoxLeft) / 2 - m.width / 2;
  return Number.isFinite(dx) && Number.isFinite(dy) ? [dx / 100, dy / 100] : [0, 0];
}

// 이모지 글꼴은 그림을 글자 상자 안 아래쪽에 그린다(Segoe UI Emoji 약 6%, 📨처럼 납작한 그림은 28%).
// 이모지마다 한 번 재서 그림 가운데를 상자 가운데로 옮긴다. 재지 못하면(캔버스 없음) 그대로.
const inkCache = new Map<string, [number, number]>();
let inkCtx: CanvasRenderingContext2D | null | undefined;
function inkOffset(emoji: string): [number, number] {
  let v = inkCache.get(emoji);
  if (v) return v;
  v = [0, 0];
  try {
    inkCtx ??= document.createElement('canvas').getContext('2d');
    if (inkCtx) {
      inkCtx.font = `100px ${EMOJI_FONT}`;
      v = inkShift(inkCtx.measureText(emoji));
    }
  } catch { /* 그대로 */ }
  inkCache.set(emoji, v);
  return v;
}

export function iconOf(block: BlockRecord | undefined): string | undefined {
  return (block?.format?.page_icon as string | undefined) || undefined;
}

export function PageIcon({ block, icon, size = 20, fallback = 'page', className }: { block?: BlockRecord; icon?: string; size?: number; fallback?: string | null; className?: string }) {
  const value = icon ?? iconOf(block);
  const isDb = block?.type === 'collection_view_page' || block?.type === 'collection_view';
  if (!value) {
    if (!fallback) return null;
    return (
      <div className={`lit-record-icon notranslate ${className ?? ''}`} style={{ width: size, height: size }}>
        <Icon name={isDb ? 'viewTable' : fallback} size={Math.round(size * 0.9)} style={{ color: 'var(--lp-sidebar-secondary-color, #818cf8)' }} />
      </div>
    );
  }
  if (value.startsWith('lit-icon:')) {
    const [, name, color] = value.split(':');
    return (
      <div className={`lit-record-icon notranslate ${className ?? ''}`} style={{ width: size, height: size }}>
        <Icon name={name} size={Math.round(size * 0.9)} style={{ color: color ? `var(${colorToken(color.slice(0, 3), 'text-accent')}, ${color})` : 'var(--lp-icon-secondary)' }} />
      </div>
    );
  }
  if (/^(https?:|\/files\/|data:)/.test(value)) {
    return (
      <div className={`lit-record-icon notranslate ${className ?? ''}`} style={{ width: size, height: size }}>
        <img src={value} alt="" style={{ width: size, height: size, objectFit: 'cover', borderRadius: size >= 40 ? 6 : 3 }} />
      </div>
    );
  }
  const fs = size * 0.9;
  const [dx, dy] = inkOffset(value);
  return (
    // 이모지 글꼴(Segoe UI Emoji 등)은 글자 폭·높이가 상자보다 커서 왼쪽 위에 붙으면 오른쪽 아래로 밀려 보인다 → 가운데 정렬
    <div className={`lit-record-icon notranslate ${className ?? ''}`} style={{ width: size, height: size, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
      <span role="img" style={{ fontSize: fs, lineHeight: 1, fontFamily: EMOJI_FONT, transform: dx || dy ? `translate(${(-dx * fs).toFixed(1)}px, ${(-dy * fs).toFixed(1)}px)` : undefined }}>
        {value}
      </span>
    </div>
  );
}
