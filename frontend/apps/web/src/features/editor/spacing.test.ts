import { describe, expect, it } from 'vitest';
import { rowSpacingStyle } from './spacing.ts';

describe('rowSpacingStyle', () => {
  it('keeps all spacing inside when there is no background', () => {
    expect(rowSpacingStyle({ top: 30, bottom: 6 }, false)).toEqual({ '--nc-pad-top': '30px', '--nc-pad-bottom': '6px', marginTop: 0, marginBottom: 0 });
  });
  it('moves spacing beyond 6px outside the background box', () => {
    expect(rowSpacingStyle({ top: 30, bottom: 8 }, true)).toEqual({ '--nc-pad-top': '6px', '--nc-pad-bottom': '6px', marginTop: 24, marginBottom: 2 });
    expect(rowSpacingStyle({ top: 2, bottom: 6 }, true)).toEqual({ '--nc-pad-top': '2px', '--nc-pad-bottom': '6px', marginTop: 0, marginBottom: 0 });
  });
});
