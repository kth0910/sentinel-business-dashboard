import { expect, test } from 'vitest';
import { randomUUIDFallback } from './randomUUID.ts';

test('randomUUIDFallback은 서로 다른 v4 UUID를 만든다', () => {
  const ids = new Set(Array.from({ length: 1000 }, randomUUIDFallback));
  expect(ids.size).toBe(1000);
  for (const id of ids) expect(id).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
});
