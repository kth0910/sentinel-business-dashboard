import { expect, it } from 'vitest';
import { inkShift } from './PageIcon.tsx';

// Windows Segoe UI Emoji를 100px로 잰 값(로컬 Chrome에서 측정)
const segoe = { width: 137.3, fontBoundingBoxAscent: 108, fontBoundingBoxDescent: 25 };

it('그림이 아래로 치우친 이모지는 위로 옮길 만큼을 돌려준다', () => {
  // 📨: 납작한 그림이 아래쪽(50.5~106.5)에 그려짐 → 가운데보다 28.5 아래
  const [dx, dy] = inkShift({ ...segoe, actualBoundingBoxAscent: 41, actualBoundingBoxDescent: 15, actualBoundingBoxLeft: -16, actualBoundingBoxRight: 119 });
  expect(dy).toBeCloseTo(0.285, 3);
  expect(Math.abs(dx)).toBeLessThan(0.02);
  // 👋: 6.5 아래
  expect(inkShift({ ...segoe, actualBoundingBoxAscent: 87, actualBoundingBoxDescent: 17, actualBoundingBoxLeft: -16, actualBoundingBoxRight: 115 })[1]).toBeCloseTo(0.065, 3);
});

it('잴 수 없는 값이면 옮기지 않는다', () => {
  expect(inkShift({ ...segoe, actualBoundingBoxAscent: NaN, actualBoundingBoxDescent: 0, actualBoundingBoxLeft: 0, actualBoundingBoxRight: 0 })).toEqual([0, 0]);
});
