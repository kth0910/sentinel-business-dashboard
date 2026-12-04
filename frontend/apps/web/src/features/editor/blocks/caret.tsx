import type { CSSProperties } from 'react';

/** 토글의 아래를 가리키는 채운 삼각형(꼭지만 살짝 둥글게). 닫힘은 -90° 돌려 오른쪽을 가리킨다. */
export function CaretDown({ className, style }: { className?: string; style?: CSSProperties }) {
  return (
    <svg viewBox="0 0 16 16" aria-hidden className={className} style={style}>
      <path d="M2.8 4.2a.8.8 0 0 0-.67 1.23l5.2 7.9a.8.8 0 0 0 1.34 0l5.2-7.9a.8.8 0 0 0-.67-1.23z" />
    </svg>
  );
}
