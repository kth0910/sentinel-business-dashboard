import { describe, expect, it, vi } from 'vitest';

// clipboard.ts parses on its own; the store, API and editor modules it also imports are not needed here
vi.mock('../../lib/blocks.ts', () => ({}));
vi.mock('../../lib/api.ts', () => ({}));
vi.mock('../../lib/store/records.ts', () => ({ records: {} }));
vi.mock('../../lib/store/session.ts', () => ({}));
const toast = vi.fn();
vi.mock('../../lib/store/ui.ts', () => ({ useUI: { getState: () => ({ toast }) } }));
vi.mock('../../lib/router.ts', () => ({}));
vi.mock('./editorState.ts', () => ({}));
vi.mock('./commands.ts', () => ({}));
vi.mock('./textHandlers.ts', () => ({}));
vi.mock('./inline/dates.ts', () => ({}));
let col = 0;
vi.mock('./blocks/factories.ts', () => ({ columnId: () => `c${col++}` }));

import { blocksToHtml, blocksToMarkdown, externalBlocks, htmlToBlocks, looksLikeMarkdown, markdownToBlocks, type ParsedBlock } from './clipboard.ts';

const clip = (items: Record<string, string>) => ({ getData: (t: string) => items[t] ?? '' }) as unknown as DataTransfer;
const text = (b: ParsedBlock) => b.title.map((d) => d[0]).join('');

describe('htmlToBlocks', () => {
  it('reads Windows clipboard HTML wrapped in StartFragment comments', () => {
    const html = '<html>\r\n<body>\r\n<!--StartFragment--><p>첫 문단 <b>굵게</b></p><p>둘째</p><!--EndFragment-->\r\n</body>\r\n</html>';
    expect(htmlToBlocks(html).map(text)).toEqual(['첫 문단 굵게', '둘째']);
  });

  it('reads Word HTML with conditional comments and drops its &nbsp; paragraphs', () => {
    const html = '<body><!--StartFragment--><p class=MsoNormal>워드<o:p></o:p></p><p class=MsoNormal><o:p>&nbsp;</o:p></p><p><!--[if !supportLists]-->항목<!--[endif]--></p><!--EndFragment--></body>';
    expect(htmlToBlocks(html).map(text)).toEqual(['워드', '항목']);
  });

  it('turns a code editor\'s HTML into one code block with indentation and blank lines', () => {
    const html = '<div style="font-family: Consolas, monospace; white-space: pre;"><div><span>function a() {</span></div><div><span>    return 1;</span></div><div><br></div><div><span>}</span></div></div>';
    const [b, ...rest] = htmlToBlocks(html);
    expect(rest).toEqual([]);
    expect(b.type).toBe('code');
    expect(text(b)).toBe('function a() {\n    return 1;\n\n}');
  });

  it('keeps the paragraphs of a list item apart', () => {
    const [li] = htmlToBlocks('<ul><li><p>첫째</p><p>둘째</p><ul><li>하위</li></ul></li></ul>');
    expect(text(li)).toBe('첫째');
    expect(li.children!.map((c) => [c.type, text(c)])).toEqual([['text', '둘째'], ['bulleted_list', '하위']]);
  });

  it('pastes a table as a table block with a header row', () => {
    const [t] = htmlToBlocks('<!--StartFragment--><table><thead><tr><th>이름</th><th>값</th></tr></thead><tbody><tr><td>A</td><td><b>1</b></td></tr><tr><td></td><td></td></tr></tbody></table>');
    expect(t.type).toBe('table');
    expect(t.format!.table_block_column_header).toBe(true);
    const cols = t.format!.table_block_column_order as string[];
    expect(t.children!.map((r) => cols.map((c) => (r.props?.[c] ?? []).map((d: [string]) => d[0]).join('')))).toEqual([['이름', '값'], ['A', '1']]);
  });

  it('keeps leading &nbsp; indentation and pre-wrap whitespace', () => {
    expect(text(htmlToBlocks('<p>&nbsp;&nbsp;들여쓰기</p>')[0])).toBe('\u00a0\u00a0들여쓰기');
    expect(text(htmlToBlocks('<p style="white-space: pre-wrap">a    b\nc</p>')[0])).toBe('a    b\nc');
  });

  it('drops links and images that cannot be opened from here', () => {
    const [p] = htmlToBlocks('<p><a href="/docs">상대</a> <a href="javascript:alert(1)">위험</a> <a href="https://x.dev">절대</a></p>');
    expect(p.title.filter((d) => d[1]).map((d) => d[1])).toEqual([[['a', 'https://x.dev']]]);
    expect(htmlToBlocks('<img src="file:///C:/clip_image001.png"><img src="/a.png">')).toEqual([]);
    expect(htmlToBlocks('<img src="//cdn.x/a.png">')[0].props!.source).toEqual([['https://cdn.x/a.png']]);
    const [d] = htmlToBlocks('<img src="data:image/png;base64,AAAA">');
    expect(d).toMatchObject({ type: 'image', upload: 'data:image/png;base64,AAAA' });
    expect(d.props).toBeUndefined();
  });
});

describe('plain text: Markdown only when it was Markdown', () => {
  it.each([
    'user_name_field 값 확인', '10~20명, 30~40명', '2*3*4 = 24', '- 메모가 아니라 그냥 문장', '2024. 12월 회의', '> 인용 아님',
    '2024. 12. 1 회의\n2024. 12. 2 회의',
  ])('leaves %j as typed', (s) => {
    expect(looksLikeMarkdown(s)).toBe(false);
    expect(externalBlocks(clip({ 'text/plain': s })).map((b) => [b.type, text(b)])).toEqual(s.split('\n').map((l) => ['text', l]));
  });

  it.each(['# 제목\n본문', '```js\nx\n```', '**굵게** 강조', '- 하나\n- 둘', '1. 하나\n2. 둘', '- [ ] 할 일', '| a | b |\n|---|---|\n| 1 | 2 |', '[링크](https://x.dev)'])(
    'reads %j as Markdown', (s) => expect(looksLikeMarkdown(s)).toBe(true),
  );

  it('does not italicize inside words or strike single tildes, even in Markdown', () => {
    expect(markdownToBlocks('# t\nuser_name 10~20 _기울임_ ~~취소~~').map((b) => b.title)).toEqual([
      [['t']], [['user_name 10~20 '], ['기울임', [['i']]], [' '], ['취소', [['s']]]],
    ]);
  });

  it('parses a Markdown table', () => {
    const [t] = markdownToBlocks('| a | b |\n|---|---|\n| 1 | **2** |');
    expect(t.type).toBe('table');
    expect(t.children).toHaveLength(2);
  });

  it('links bare URLs in plain text', () => {
    expect(externalBlocks(clip({ 'text/plain': '참고 https://x.dev 확인' }))[0].title).toEqual([['참고 '], ['https://x.dev', [['a', 'https://x.dev']]], [' 확인']]);
  });
});

describe('copying a table block out', () => {
  const table: ParsedBlock = {
    type: 'table', title: [], format: { table_block_column_order: ['x', 'y'], table_block_column_header: true },
    children: [
      { type: 'table_row', title: [], props: { x: [['이름']], y: [['값']] } },
      { type: 'table_row', title: [], props: { x: [['a|b']], y: [['굵게', [['b']]], ['\n둘째 줄']] } },
      { type: 'table_row', title: [], props: { x: [['빈칸']] } },
    ],
  };

  it('writes an HTML table with the header row in <thead>', () => {
    expect(blocksToHtml([table])).toBe('<table><thead><tr><th>이름</th><th>값</th></tr></thead><tbody><tr><td>a|b</td><td><strong>굵게</strong><br>둘째 줄</td></tr><tr><td>빈칸</td><td></td></tr></tbody></table>');
  });

  it('writes a GFM table with | and line breaks escaped', () => {
    expect(blocksToMarkdown([table])).toBe('| 이름 | 값 |\n| --- | --- |\n| a\\|b | **굵게**<br>둘째 줄 |\n| 빈칸 |  |');
  });

  it('pastes back as the same table', () => {
    const [t] = htmlToBlocks(blocksToHtml([table]));
    expect(t.type).toBe('table');
    expect(t.format!.table_block_column_header).toBe(true);
    expect(t.children).toHaveLength(3);
    expect(looksLikeMarkdown(blocksToMarkdown([table]))).toBe(true);
  });
});

describe('HTML the parser cannot read', () => {
  it('falls back to the plain text and says so', () => {
    const parse = vi.spyOn(DOMParser.prototype, 'parseFromString').mockImplementation(() => { throw new Error('깨진 HTML'); });
    const err = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    toast.mockClear();
    try {
      expect(externalBlocks(clip({ 'text/html': '<p>x</p>', 'text/plain': '첫 줄\n둘째 줄' })).map(text)).toEqual(['첫 줄', '둘째 줄']);
      expect(toast).toHaveBeenCalledWith('서식을 읽지 못해 일반 텍스트로 붙여 넣었습니다');
      // nothing to fall back to: the error goes up to the paste handler, which reports it
      expect(() => externalBlocks(clip({ 'text/html': '<p>x</p>' }))).toThrow('깨진 HTML');
    } finally {
      parse.mockRestore();
      err.mockRestore();
    }
  });
});

describe('VS Code clipboard', () => {
  it('pastes several lines as a code block in its language', () => {
    const [b] = externalBlocks(clip({ 'text/plain': 'a()\n  b()\n', 'vscode-editor-data': '{"mode":"typescriptreact"}', 'text/html': '<div>x</div>' }));
    expect(b).toMatchObject({ type: 'code', title: [['a()\n  b()']], props: { language: [['TypeScript']] } });
  });

  it('pastes part of one line as text and Markdown files as Markdown', () => {
    expect(externalBlocks(clip({ 'text/plain': '  user_name', 'vscode-editor-data': '{"mode":"python"}' }))).toEqual([{ type: 'text', title: [['user_name']] }]);
    expect(externalBlocks(clip({ 'text/plain': '# 제목', 'vscode-editor-data': '{"mode":"markdown"}' }))[0].type).toBe('header');
  });
});
