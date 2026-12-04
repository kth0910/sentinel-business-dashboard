"""가져오기 해석기: Markdown·HTML·ZIP(내보내기 모양) → 블록 명세. DB를 쓰지 않는다."""
import io
import time
import zipfile

import pytest

from app.transfer.htmlin import parse_html
from app.transfer.markdown import parse_inline, parse_markdown
from app.transfer.parsectx import ImportTooLarge, ParseCtx
from app.transfer.zipin import IMAGE_TOKEN, count_pages, replace_image_urls, title_from_file_name, zip_specs


def _plain(rich: list) -> str:
    return "".join(d[0] for d in rich)


def test_inline_marks():
    r = parse_inline("**굵게** *기울임* `코드` [링크](https://a.com) ~~취소~~ $x^2$ <u>밑줄</u>", ParseCtx())
    anns = {d[0]: d[1] for d in r if len(d) > 1}
    assert anns["굵게"] == [["b"]] and anns["기울임"] == [["i"]] and anns["코드"] == [["c"]]
    assert anns["링크"] == [["a", "https://a.com"]] and anns["취소"] == [["s"]] and anns["밑줄"] == [["_"]]
    assert anns["⁍"] == [["e", "x^2"]]
    # 중첩, 이스케이프, 단어 속 밑줄은 기울임이 아님
    r = parse_inline("**굵고 *기울임***", ParseCtx())
    assert ["기울임", [["b"], ["i"]]] in r
    assert _plain(parse_inline(r"\*별\* snake_case_name", ParseCtx())) == "*별* snake_case_name"


def test_inline_rejects_unsafe_links():
    r = parse_inline("[클릭](javascript:alert(1)) [상대](../a.md) <https://ok.com>", ParseCtx())
    assert all(a[0] != "a" or a[1].startswith("https://") for d in r if len(d) > 1 for a in d[1])
    assert _plain(r).startswith("클릭 상대")


@pytest.mark.parametrize("src", [
    "*" * 20000, "[" * 10000 + "](" * 3000, "**a " * 5000, "_a " * 6000, "`" * 19000, "$a" * 9000,
    "*a" * 9000, "~~a" * 6000, "<u>" * 6000, "[a](" * 4000, "<mark>" * 3000,
])
def test_inline_is_fast(src):
    t0 = time.monotonic()
    parse_inline(src, ParseCtx())
    assert time.monotonic() - t0 < 2


def test_markdown_blocks():
    src = """---
title: 앞머리 제목
---
문단 한 줄
둘째 줄

- 항목
  - 하위
- [x] 끝남
1. 하나

> 인용

```py
print(1)
```

| 가 | 나 |
|---|---|
| 1 | 2 |

---

<aside>
🔥 콜아웃
</aside>

<details>
<summary>토글</summary>

안쪽
</details>

![그림](https://x.com/a.png)
![로컬](a.png)

$$
E=mc^2
$$
"""
    title, blocks = parse_markdown(src, ParseCtx())
    assert title == "앞머리 제목"
    types = [b["type"] for b in blocks]
    assert types == ["text", "bulleted_list", "to_do", "numbered_list", "quote", "code", "table", "divider", "callout",
                     "toggle", "image", "equation"]
    assert blocks[0]["text"] == [["문단 한 줄\n둘째 줄"]]
    assert blocks[1]["children"][0]["type"] == "bulleted_list" and blocks[2]["checked"] is True
    assert blocks[5]["language"] == "Python" and blocks[5]["text"] == "print(1)"
    assert blocks[6]["table"][1][0] == [["1"]] and blocks[6]["table_header"] is True
    assert blocks[8]["icon"] == "🔥" and blocks[8]["text"] == [["콜아웃"]]
    assert blocks[9]["children"][0]["text"] == [["안쪽"]]
    assert blocks[10]["url"] == "https://x.com/a.png" and blocks[11]["text"] == "E=mc^2"
    # 맨 앞 # 제목은 페이지 제목
    title, blocks = parse_markdown("# 회의록\n\n본문", ParseCtx())
    assert title == "회의록" and blocks == [{"type": "text", "text": [["본문"]]}]


def test_markdown_depth_and_budget():
    deep = "".join("  " * i + "- x\n" for i in range(300))
    t0 = time.monotonic()
    _, blocks = parse_markdown(deep, ParseCtx())
    depth, b = 0, blocks[0]
    while b.get("children"):
        depth, b = depth + 1, b["children"][0]
    assert depth <= 21
    _, blocks = parse_markdown(">" * 3000 + " 깊은 인용", ParseCtx())
    assert "깊은 인용" in str(blocks)
    for src in ["<details>\n" * 3000, "<aside>\n" * 3000, "\n" * 200000 + "a", "- a\n" * 5000]:
        parse_markdown(src, ParseCtx())
    assert time.monotonic() - t0 < 5
    with pytest.raises(ImportTooLarge):
        parse_markdown("문단\n\n" * 30, ParseCtx(budget=[10]))


def test_html_blocks():
    src = """<html><head><title>문서 제목</title><style>p{}</style></head><body>
    <script>alert(1)</script>
    <h2>소제목</h2><p>글 <b>굵게</b> <a href="javascript:x">나쁜</a> <a href="https://a.com">좋은</a></p>
    <ul class="to-do-list"><li><div class="checkbox checkbox-on"></div>끝</li><li>안 끝</li></ul>
    <ol><li>하나<ul><li>안쪽</li></ul></li></ol>
    <figure class="callout"><div class="icon">⚠️</div><div>주의</div></figure>
    <details><summary>접기</summary><p>안</p></details>
    <table><tr><th>가</th><th>나</th></tr><tr><td>1</td></tr></table>
    <pre><code class="language-js">let a = 1 &lt; 2;</code></pre>
    <img src="https://x.com/a.png"><img src="data:image/png;base64,AAAA">
    </body></html>"""
    title, blocks = parse_html(src, ParseCtx())
    assert title == "문서 제목"
    types = [b["type"] for b in blocks]
    assert types == ["sub_header", "text", "to_do", "to_do", "numbered_list", "callout", "toggle", "table", "code", "image"]
    assert "alert" not in str(blocks)
    para = blocks[1]["text"]
    assert ["굵게", [["b"]]] in para and ["좋은", [["a", "https://a.com"]]] in para and [" 나쁜 "] in para
    assert blocks[2]["checked"] is True and blocks[3]["checked"] is False
    assert blocks[4]["children"][0]["text"] == [["안쪽"]]
    assert blocks[5]["icon"] == "⚠️" and blocks[5]["text"] == [["주의"]]
    assert blocks[7]["table"][1] == [[["1"]], []] and blocks[7]["table_header"] is True
    assert blocks[8]["text"] == "let a = 1 < 2;" and blocks[8]["language"] == "JavaScript"


def test_html_deep_nesting():
    src = "<div>" * 5000 + "깊은 글" + "</div>" * 5000 + "<ul><li>" * 2000 + "목록"
    t0 = time.monotonic()
    _, blocks = parse_html(src, ParseCtx())
    assert "깊은 글" in str(blocks) and "목록" in str(blocks)
    assert time.monotonic() - t0 < 5


def _zip(files: dict[str, bytes | str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data.encode() if isinstance(data, str) else data)
    return buf.getvalue()


PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32


def test_zip_export_layout():
    h = "0123456789abcdef0123456789abcdef"
    data = _zip({
        f"Export/홈 {h}.md": f"# 홈\n\n![그림](홈%20{h}/pic.png)\n\n[하위](홈%20{h}/하위%20{h}.md)\n\n[다른 링크](목록%20{h}.csv)\n",
        f"Export/홈 {h}/pic.png": PNG,
        f"Export/홈 {h}/하위 {h}.md": "# 하위\n\n하위 본문",
        f"Export/홈 {h}/고아 {h}.md": "고아 본문",
        f"Export/목록 {h}.csv": "이름,수\n가,1\n나,2\n",
        f"Export/목록 {h}/가 {h}.md": "# 가\n\n수: 1\n\n행 본문",
        "Export/../../evil.md": "탈출",
        "Export/.hidden.md": "숨김",
    })
    specs, images = zip_specs(data, [20_000])
    assert [s.get("text") or s["db"]["name"] for s in specs] == ["목록", "홈"]  # 파일 이름 순
    specs.reverse()
    home = specs[0]
    kinds = [c["type"] for c in home["children"]]
    assert kinds == ["image", "page", "text", "page"]  # 링크된 하위는 그 자리, 링크 안 된 고아는 끝에
    assert home["children"][0]["url"].startswith(IMAGE_TOKEN) and images[0][1].endswith("pic.png")
    link = home["children"][2]["text"][0]
    assert link[1][0][0] == "a" and link[1][0][1] == "/" + specs[1]["id"].replace("-", "")
    db = specs[1]["db"]
    assert len(db["rows"]) == 2 and _plain(db["rows"][0]["children"][0]["text"]) == "행 본문"
    assert "탈출" not in str(specs) and "숨김" not in str(specs)
    assert count_pages(specs) == (3, 1)
    replace_image_urls(specs, {})
    assert [c["type"] for c in home["children"]] == ["page", "text", "page"]


def test_zip_current_notion_layout_folders_without_ids():
    """지금 노션 내보내기: 하위 폴더에 ID가 없고("홈/"), 데이터베이스 링크는 보기 하나(.csv)를 가리킨다."""
    h = "0123456789abcdef0123456789abcdef"
    data = _zip({
        f"Export/홈 {h}.md": (f"# 홈\n\n[**하위**](%ED%99%88/%ED%95%98%EC%9C%84%20{h}.md)\n\n- 묶음\n    \n    [완료(끝)](홈/완료(끝)%20{h}.md)\n    \n"
                             f"[목록](홈/목록%20{h}.csv)\n"),
        f"Export/홈/하위 {h}.md": "# 하위\n\n본문",
        f"Export/홈/완료(끝) {h}.md": "# 완료(끝)\n\n끝난 일",
        f"Export/홈/목록 {h}.csv": "이름\n가\n",
        f"Export/홈/목록 {h}_all.csv": "이름,수\n가,1\n11.30 나,2\n,3\n",
        f"Export/홈/목록/가 {h}.md": "# 가\n\n수: 1\n\n행 본문",
        f"Export/홈/목록/11 30 나 {h}.md": "# 11.30 나\n\n나 본문",  # 파일 이름에서는 "."이 빈칸
        f"Export/홈/목록/제목 없음 {h}.md": "# 제목 없음\n\n빈 제목 본문",
        f"Export/홈/목록/템플릿 {h}.md": "# 템플릿\n\n템플릿 본문",  # CSV에 없는 행 페이지
    })
    specs, _ = zip_specs(data, [20_000])
    assert len(specs) == 1  # 같은 이름의 폴더 페이지가 따로 생기지 않는다
    home = specs[0]
    assert [c["type"] for c in home["children"]] == ["page", "bulleted_list", "collection_view"]  # 링크 자리 DB는 페이지 안 표로
    assert home["children"][1]["children"][0]["type"] == "page"  # 목록 안의 링크도 하위 페이지로
    db = home["children"][2]["db"]
    assert "1" in str(db["rows"][0]["values"])  # _all.csv(전체 열)를 쓴다
    assert db["name"] == "목록"  # "목록 <id>_all.csv"에서 ID까지 뗀다
    assert [_plain(r["children"][0]["text"]) for r in db["rows"]] == ["행 본문", "나 본문", "빈 제목 본문", "템플릿 본문"]
    assert db["rows"][3]["values"] == {"title": "템플릿"}
    assert "a" not in str([x for c in home["children"] for x in (c.get("text") or [])])  # 링크로 남은 것 없음


def test_zip_flat_notion_export_without_folders():
    """폴더 없이 모든 파일을 한 곳에 둔 내보내기: 링크로 하위를 잇고, 같은 제목 행 페이지는 값이 맞는 데이터베이스로."""
    a, b, c, d, e, f = ("a" * 32, "b" * 32, "c" * 32, "d" * 32, "e" * 32, "f" * 32)
    data = _zip({
        f"2020 {d}.md": "# 2020\n\n매출: 1,000\n\n가 메모",  # 이름순으로 맨 앞이지만 행 페이지
        f"2020 {e}.md": "# 2020\n\n매출: 2,000\n\n나 메모",
        f"2020 {f}.md": "# 2020\n\n매출: 9\n",  # 어느 행과도 값이 안 맞고 남는 것 없음 → 맞는 쪽부터 짝지은 뒤
        f"재무 {b}.md": f"# 재무\n\n[가사](%EA%B0%80%EC%82%AC%20{c}.csv)\n\n[나사](%EB%82%98%EC%82%AC%20{a}.csv)",
        f"가사 {c}.csv": "연도\n2020\n",
        f"가사 {c}_all.csv": "연도,매출\n2020,\"1,000\"\n",
        f"나사 {a}.csv": "연도\n2020\n",
        f"나사 {a}_all.csv": "연도,매출\n2020,\"2,000\"\n",
        f"홈 {a}.md": f"# 홈\n\n[재무](%EC%9E%AC%EB%AC%B4%20{b}.md)",
    })
    specs, _ = zip_specs(data, [20_000])
    assert [s.get("text") for s in specs] == ["홈", "2020"]  # 남은 행 페이지 하나만 맨 위에
    [fin] = specs[0]["children"]
    assert fin["text"] == "재무" and [x["type"] for x in fin["children"]] == ["collection_view", "collection_view"]
    bodies = {x["db"]["name"]: _plain(x["db"]["rows"][0]["children"][0]["text"]) for x in fin["children"]}
    assert bodies == {"가사": "가 메모", "나사": "나 메모"}


def test_zip_nested_and_limits():
    inner = _zip({"a.md": "# A\n\n본문", "b.html": "<h1>B</h1><p>비</p>", "c.txt": "씨\n\n둘"})
    specs, _ = zip_specs(_zip({"Export-1.zip": inner}), [20_000])
    assert sorted(s["text"] for s in specs) == ["A", "B", "c"]
    with pytest.raises(ImportTooLarge):
        zip_specs(_zip({f"p{i}.md": "가\n\n나\n\n다" for i in range(50)}), [100])
    from app.transfer.ziputil import ZipError
    with pytest.raises(ZipError):
        zip_specs(_zip({"a.png": PNG}), [100])
    with pytest.raises(ZipError):
        zip_specs(b"not a zip", [100])


def test_title_from_file_name():
    assert title_from_file_name("dir/회의록 0123456789abcdef0123456789abcdef.md") == "회의록"
    assert title_from_file_name("목록_all.csv") == "목록"
    assert title_from_file_name(".md") == "제목 없음"


def test_markdown_heading_fence_table_forms():
    _, blocks = parse_markdown("본문\n\n## 소제목 ##\n\n### C# 언어\n\n#\n\n```  python  \nx\n```\n\n|가|나|\n| :-- | --: |\n|1|2|", ParseCtx())
    assert [b["type"] for b in blocks] == ["text", "sub_header", "sub_sub_header", "header", "code", "table"]
    assert blocks[1]["text"] == [["소제목"]] and blocks[2]["text"] == [["C# 언어"]] and blocks[4]["language"] == "Python"
    title, _ = parse_markdown("---\ntitle:   \"따옴표 제목\"  \n---\n본문", ParseCtx())
    assert title == "따옴표 제목"
    _, blocks = parse_markdown("<details><summary>요약</summary>\n안쪽\n</details>", ParseCtx())
    assert blocks[0]["type"] == "toggle" and blocks[0]["text"] == [["요약"]]


@pytest.mark.parametrize("src", [
    "#" + " " * 19990 + "x",  # 제목 끝 공백·# 되돌아가기
    "# a" + " #" * 9990 + " x",
    "```" + " " * 19990 + "`",  # 코드 울타리
    "a|b\n" + "|" + " " * 19990 + "-",  # 표 구분 줄
    "---\ntitle:" + " " * 19990 + "x\n---\n",  # 앞머리 제목
    "<details>\n" + "<summary>" * 3000,
    "http://a" + ")" * 19000 + "b",
    "`a`" * 6000,  # 이웃 조각 합치기
])
def test_markdown_adversarial_lines_are_fast(src):
    t0 = time.monotonic()
    parse_markdown(src, ParseCtx())
    assert time.monotonic() - t0 < 2


def test_html_split_text_is_fast():
    src = "<p>" + "가<!---->" * 100000 + "</p>"
    t0 = time.monotonic()
    _, blocks = parse_html(src, ParseCtx())
    assert time.monotonic() - t0 < 5
    assert blocks[0]["text"] == [["가" * 100000]]


def test_table_type_inference_long_values():
    from app.transfer.table import infer_column_type

    assert infer_column_type("메일", ["a@b.com", "kim@example.co.kr"]) == "email"
    assert infer_column_type("메일", ["a@b", "a@@b.com"]) != "email"
    t0 = time.monotonic()
    assert infer_column_type("x", ["a@" + "." * 50000 + "@"]) == "text"
    assert infer_column_type("x", ["1" * 5000]) == "text"
    assert time.monotonic() - t0 < 1


def test_title_from_file_name_long_spaces():
    t0 = time.monotonic()
    assert title_from_file_name("a" + " " * 50000 + "b.md").startswith("a")
    assert time.monotonic() - t0 < 1
    assert title_from_file_name("문서  ABCDEF0123456789abcdef0123456789.md") == "문서"
    assert title_from_file_name("x0123456789abcdef0123456789abcdef.md") == "x0123456789abcdef0123456789abcdef"


def test_zip_entry_count_and_shared_budget():
    from app.transfer.ziputil import MAX_NAME, ZipBudget, ZipError, clean_entry_name, declared_entries, read_zip

    many = _zip({f"{i}.md": "" for i in range(30)})
    assert declared_entries(many) == 30
    with pytest.raises(ZipError):
        read_zip(many, ZipBudget(entries=10))
    assert clean_entry_name("a/" * (MAX_NAME // 2) + "b.md") is None
    # 한 요청의 ZIP들은 풀기 예산 하나를 나눠 쓴다
    zb = ZipBudget(bytes=3000)
    one = _zip({"a.md": "가" * 600})
    zip_specs(one, [20_000], zb)
    with pytest.raises(ZipError):
        zip_specs(one, [20_000], zb)
