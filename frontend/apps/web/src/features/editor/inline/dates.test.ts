import { describe, expect, it } from 'vitest';
import { parseNaturalDate } from './dates.ts';

// "@" 메뉴의 날짜 해석: 영어와 한국어를 모두 읽는다. 2026-10-20은 화요일.
const NOW = new Date(2026, 9, 20, 12, 0);
const parse = (q: string) => {
  const p = parseNaturalDate(q, NOW);
  return p ? [p.value.start_date, p.value.start_time ?? null, p.remind] : null;
};

describe('parseNaturalDate', () => {
  it('English still works', () => {
    expect(parse('tomorrow 3pm')).toEqual(['2026-10-21', '15:00', false]);
    expect(parse('Oct 25, 2026')).toEqual(['2026-10-25', null, false]);
    expect(parse('remind me friday')).toEqual(['2026-10-23', null, true]);
  });

  it('Korean dates and times', () => {
    expect(parse('내일 오후 3시')).toEqual(['2026-10-21', '15:00', false]);
    expect(parse('오늘 오전 9시 30분')).toEqual(['2026-10-20', '09:30', false]);
    expect(parse('10월 25일')).toEqual(['2026-10-25', null, false]);
    expect(parse('2027년 1월 3일 15시')).toEqual(['2027-01-03', '15:00', false]);
    expect(parse('금요일')).toEqual(['2026-10-23', null, false]);
    expect(parse('다음 주 금요일')).toEqual(['2026-10-30', null, false]);
    expect(parse('지난 월요일')).toEqual(['2026-10-19', null, false]);
    expect(parse('3일 후')).toEqual(['2026-10-23', null, false]);
    expect(parse('2주 전')).toEqual(['2026-10-06', null, false]);
    expect(parse('알림 내일')).toEqual(['2026-10-21', null, true]);
    expect(parse('안녕하세요')).toBeNull();
  });
});
