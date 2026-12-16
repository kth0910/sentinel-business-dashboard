"""가져오기·내보내기 공통 기반: 표(CSV) 해석·형 추정, ZIP 읽기 상한, 블록 명세 → 연산, 무거운 일 자리."""
import asyncio
import io
import threading
import time
import zipfile

import pytest

from app.rpc.errors import RateLimitedError
from app.transfer import limits
from app.transfer.spec import OpsBuilder, encode_row_value
from app.transfer.table import (
    TableTooLarge,
    clean_types,
    infer_column_type,
    parse_date_cell,
    parse_table,
    rows_to_db,
    to_csv,
)
from app.transfer.ziputil import ZipBudget, ZipError, clean_entry_name, read_zip, safe_entry_name, write_zip


def make_zip(entries: dict[str, bytes], *, compress=zipfile.ZIP_DEFLATED) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=compress) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


# ---------- 표 ----------

def test_parse_table_sniff_and_bom():
    assert parse_table("\ufeff이름;나이\n홍길동;30\n") == [["이름", "나이"], ["홍길동", "30"]]
    assert parse_table("a\tb\n1\t2", "tsv") == [["a", "b"], ["1", "2"]]
    assert parse_table('a,b\n"x, y",2\n\n') == [["a", "b"], ["x, y", "2"]]


def test_parse_table_limits():
    with pytest.raises(TableTooLarge):
        parse_table("a\n" + "x\n" * 10_001)
    with pytest.raises(TableTooLarge):
        parse_table(",".join(f"c{i}" for i in range(201)))


def test_infer_types():
    assert infer_column_type("완료", ["Yes", "no", "TRUE"]) == "checkbox"
    # 화면에 보이는 한국어 체크박스 표기
    assert infer_column_type("완료", ["체크됨", "체크 해제됨", "예", "아니요"]) == "checkbox"
    assert infer_column_type("금액", ["1,200", "$3.50", "40%"]) == "number"
    assert infer_column_type("날짜", ["2026-12-01", "2026년 1월 3일", "12/02/2026"]) == "date"
    assert infer_column_type("주소", ["https://a.com", "http://b.kr/x"]) == "url"
    assert infer_column_type("메일", ["a@b.com", "c@d.kr"]) == "email"
    assert infer_column_type("태그", ["a, b", "c"]) == "multi_select"
    assert infer_column_type("상태", ["진행", "완료", "진행", "완료"]) == "select"
    assert infer_column_type("메모", ["긴 글 하나", "또 다른 글", "세 번째 글"]) == "text"
    assert parse_date_cell("Oct 20, 2026") == "2026-10-20"
    assert parse_date_cell("2026-13-01") is None


def test_rows_to_db_and_types():
    db = rows_to_db("고객", [["이름", "나이", "메모", "가입"], ["홍", "30", "x", "2026-01-02"], ["김", "41", "", "2026-02-03"]],
                    {2: "skip", 1: "text"})
    names = {p["name"]: (pid, p["type"]) for pid, p in db["schema"].items()}
    assert names["이름"] == ("title", "title")
    assert names["나이"][1] == "text"
    assert "메모" not in names
    assert names["가입"][1] == "date"
    first = db["rows"][0]["values"]
    assert first["title"] == "홍" and first[names["가입"][0]] == {"date": "2026-01-02"}
    assert clean_types({"1": "number", "2": "skip", "x": "text", "3": "formula"}) == {1: "number", 2: "skip"}


def test_to_csv_roundtrip():
    rows = [["이름", "메모"], ["홍", 'a,"b"\n줄']]
    text = to_csv(rows)
    assert text.startswith("\ufeff") and "\r\n" in text
    assert parse_table(text) == rows


def test_to_csv_blocks_formula_cells():
    # 엑셀이 수식으로 실행하지 않게 앞에 '를 붙인다. 음수 같은 숫자는 그대로 둔다
    rows = [["=HYPERLINK(\"http://x\")", "+1+2", "@SUM(A1)", "-cmd", "\t=1", "-5", "-3.5", "1-2", "a=b"]]
    out = parse_table(to_csv(rows))[0]
    assert out == ["'=HYPERLINK(\"http://x\")", "'+1+2", "'@SUM(A1)", "'-cmd", "'\t=1", "-5", "-3.5", "1-2", "a=b"]


# ---------- ZIP ----------

def test_read_zip_cleans_names():
    data = make_zip({"a/b.md": b"x", "../evil.md": b"x", "/abs.md": b"x", "c:\\win.md": b"x", "a/../../up.md": b"x",
                     ".hidden/x.md": b"x", "__MACOSX/a.md": b"x", "dir/": b"", "a\\c.md": b"y"})
    names = sorted(e.name for e in read_zip(data, ZipBudget()))
    assert names == ["a/b.md", "a/c.md"]
    assert clean_entry_name("a/./b") == "a/b"
    assert safe_entry_name("../../x/./y") == "x/y"


def test_zip_budget_bytes_counts_real_output():
    data = make_zip({"big.txt": b"0" * (3 * 1024 * 1024)})
    assert len(data) < 100_000  # 압축률이 큰 항목
    with pytest.raises(ZipError):
        read_zip(data, ZipBudget(bytes=1024 * 1024))
    budget = ZipBudget(bytes=4 * 1024 * 1024)
    assert len(read_zip(data, budget)[0].data) == 3 * 1024 * 1024
    with pytest.raises(ZipError):
        read_zip(data, budget)  # 예산은 함께 줄어든다(중첩 ZIP)


def test_zip_lying_header_and_entries():
    data = bytearray(make_zip({"a.txt": b"1" * 50_000}, compress=zipfile.ZIP_STORED))
    # 중앙 디렉터리의 풀린 크기를 작게 속여도 실제로 읽은 양으로 센다(zipfile은 CRC·크기 불일치로 실패)
    idx = data.rfind(b"PK\x01\x02")
    data[idx + 24: idx + 28] = (10).to_bytes(4, "little")
    with pytest.raises(ZipError):
        read_zip(bytes(data), ZipBudget(bytes=1000))
    many = make_zip({f"f{i}.txt": b"x" for i in range(30)})
    with pytest.raises(ZipError):
        read_zip(many, ZipBudget(entries=10))
    with pytest.raises(ZipError):
        read_zip(b"not a zip", ZipBudget())


def test_write_zip(tmp_path):
    src = tmp_path / "f.bin"
    src.write_bytes(b"abc")
    out = tmp_path / "o.zip"
    assert write_zip(out, [("../a/b.md", b"# hi"), ("a/f.bin", src), ("a/b.md", b"dup")]) == 2
    with zipfile.ZipFile(out) as zf:
        assert sorted(zf.namelist()) == ["a/b.md", "a/f.bin"]
        assert zf.read("a/b.md") == b"# hi"


# ---------- 블록 명세 ----------

def test_ops_builder_blocks():
    b = OpsBuilder("s1", "u1", now=1000)
    root = b.block({"type": "page", "text": "제목", "icon": "📄", "children": [
        {"type": "text", "text": [["굵게", [["b"]]]]},
        {"type": "to_do", "text": "할 일", "checked": True},
        {"type": "code", "text": "print(1)", "language": "Python"},
        {"type": "image", "url": "https://x.com/a.png"},
        {"type": "table", "table": [["a", "b"], ["1"]]},
        {"type": "bulleted_list", "text": "위", "children": [{"type": "bulleted_list", "text": "아래"}]},
    ]}, "s1", "space", {"permissions": [{"type": "user_permission", "role": "editor", "user_id": "u1"}]})
    recs = {op["args"]["id"]: op["args"] for op in b.ops}
    page = recs[root]
    assert page["parent_table"] == "space" and page["permissions"][0]["user_id"] == "u1"
    assert page["properties"]["title"] == [["제목"]] and page["format"]["page_icon"] == "📄"
    kids = [recs[c] for c in page["content"]]
    assert [k["type"] for k in kids] == ["text", "to_do", "code", "image", "table", "bulleted_list"]
    assert kids[1]["properties"]["checked"] == [["Yes"]]
    assert kids[2]["properties"]["language"] == [["Python"]]
    assert kids[3]["properties"]["source"] == [["https://x.com/a.png"]]
    table = kids[4]
    assert len(table["format"]["table_block_column_order"]) == 2 and len(table["content"]) == 2
    assert recs[kids[5]["content"][0]]["parent_id"] == kids[5]["id"]
    # 부모 연산이 자식보다 먼저
    order = [op["args"]["id"] for op in b.ops]
    for rec in recs.values():
        if rec.get("parent_table") == "block":
            assert order.index(rec["parent_id"]) < order.index(rec["id"])
    assert b.block_count == len([o for o in b.ops if o["pointer"]["table"] == "block"])


def test_ops_builder_database():
    db = rows_to_db("할 일", [["이름", "끝남", "점수", "날짜", "태그"],
                              ["A", "yes", "3", "2026-12-01", "x, y"], ["B", "no", "4.5", "", "z"]], {5: "skip"})
    db["schema"]["tags"] = {"name": "분류", "type": "multi_select", "options": ["x", "y"]}
    db["rows"][0]["values"]["tags"] = ["x", "y"]
    db["rows"][0]["children"] = [{"type": "text", "text": "행 본문"}]
    b = OpsBuilder("s1", "u1", now=1000)
    bid = b.block({"type": "collection_view_page", "db": db}, "s1", "space")
    by_table: dict[str, list] = {}
    for op in b.ops:
        by_table.setdefault(op["pointer"]["table"], []).append(op["args"])
    col = by_table["collection"][0]
    view = by_table["collection_view"][0]
    block = next(r for r in by_table["block"] if r["id"] == bid)
    assert block["collection_id"] == col["id"] and block["view_ids"] == [view["id"]]
    assert "title" not in block.get("properties", {})
    rows = [r for r in by_table["block"] if r.get("parent_table") == "collection"]
    assert view["page_sort"] == [r["id"] for r in rows]
    by_name = {p["name"]: pid for pid, p in col["schema"].items()}
    a = rows[0]["properties"]
    assert a[by_name["끝남"]] == [["Yes"]] and a[by_name["점수"]] == [["3"]]
    assert a[by_name["날짜"]] == [["‣", [["d", {"type": "date", "start_date": "2026-12-01"}]]]]
    assert a["tags"] == [["x,y"]]
    assert rows[1]["properties"][by_name["점수"]] == [["4.5"]]
    assert rows[0]["created_time"] < rows[1]["created_time"]
    assert len(rows[0]["content"]) == 1


def test_encode_row_value():
    assert encode_row_value({"type": "number"}, "₩1,200") == [["1200"]]
    assert encode_row_value({"type": "number"}, "abc") is None
    assert encode_row_value({"type": "select"}, "a,b") == [["a b"]]
    assert encode_row_value({"type": "checkbox"}, "✅") == [["Yes"]]
    assert encode_row_value({"type": "checkbox"}, "체크됨") == [["Yes"]]
    assert encode_row_value({"type": "checkbox"}, "체크 해제됨") == [["No"]]
    assert encode_row_value({"type": "date"}, {"date": "2026-01-01", "end": "2026-01-02"})[0][1][0][1]["type"] == "daterange"
    assert encode_row_value({"type": "text"}, "") is None


# ---------- 무거운 일 자리 ----------

async def test_heavy_slots(monkeypatch):
    monkeypatch.setattr(limits, "WAIT_SECONDS", 0.3)
    gate = threading.Event()
    running = []

    def work():
        running.append(1)
        gate.wait(5)
        return threading.get_ident()

    first = [asyncio.create_task(limits.run_heavy(work)) for _ in range(limits.MAX_HEAVY)]
    for _ in range(50):
        if len(running) == limits.MAX_HEAVY:
            break
        await asyncio.sleep(0.02)
    assert len(running) == limits.MAX_HEAVY
    start = time.monotonic()
    with pytest.raises(RateLimitedError):
        await limits.run_heavy(work)  # 자리가 없으면 기다리다 거절
    assert time.monotonic() - start >= 0.25
    gate.set()
    idents = await asyncio.gather(*first)
    assert threading.get_ident() not in idents  # 이벤트 루프 스레드가 아님
    assert await limits.run_heavy(lambda: 7) == 7


def test_hit_window():
    limits.reset_limits()
    assert limits.hit("k", 3, 60_000, 2)
    assert not limits.hit("k", 3, 60_000, 2)
    assert limits.hit("k", 3, 60_000)
    assert not limits.hit("k", 3, 60_000)
    limits.reset_limits()


def _table_snapshot():
    from app.transfer.snapshot import Snapshot

    page = {"id": "p1", "type": "page", "alive": True, "properties": {"title": [["보고"]]},
            "format": {"page_icon": "📨"}, "content": ["t1"]}
    table = {"id": "t1", "type": "table", "alive": True, "parent_id": "p1", "parent_table": "block", "content": ["r1", "r2"],
             "format": {"table_block_column_order": ["a", "b"], "table_block_column_header": True,
                        "table_block_column_format": {"a": {"width": 300}, "b": {"color": "gray"}}}}
    r1 = {"id": "r1", "type": "table_row", "alive": True, "parent_id": "t1", "parent_table": "block",
          "properties": {"a": [["머리"]], "b": [["둘"]]}}
    r2 = {"id": "r2", "type": "table_row", "alive": True, "parent_id": "t1", "parent_table": "block",
          "properties": {"a": [["칸"]]}, "format": {"block_color": "green_background", "cell_format": {"b": {"color": "blue_background"}}}}
    snap = Snapshot(user_id="u", records={"block": {b["id"]: b for b in (page, table, r1, r2)}})
    snap.index()
    return snap


def test_html_table_keeps_widths_and_colors():
    from app.transfer.render import Options, export_tree

    files, root = export_tree(_table_snapshot(), "p1", Options(format="html"))
    doc = dict(files)[root].decode()
    # 칸 너비는 비율(300:120), 표는 원래 너비까지만
    assert 'style="width:100%;max-width:420px;table-layout:fixed"' in doc and '<col style="width:71.43%">' in doc
    # 열 글자색 + 행 배경, 칸 배경이 행 배경을 덮는다
    # 웹메일이 <col>을 지워도 되게 첫 행 칸에도 너비
    assert '<th class="color-gray" style="width:28.57%">둘</th>' in doc
    assert '<td class="color-green_background">칸</td>' in doc
    assert '<td class="color-gray color-blue_background"></td>' in doc
    assert "📨" in doc and '<h1 class="page-title">보고</h1>' in doc


def test_mail_html_has_no_header_and_inline_styles():
    from app.transfer.render import Options, export_tree

    files, root = export_tree(_table_snapshot(), "p1", Options(format="html", mail=True))
    doc = dict(files)[root].decode()
    assert "<style" not in doc and "📨" not in doc and "page-title" not in doc
    assert "<body style=" in doc and "<td" in doc and "border: 1px solid" in doc


def test_mail_html_has_no_background_none():
    """Outlook PC는 background:none이 있으면 "웹 브라우저에서 메시지를 확인" 안내를 띄운다(운영 메일로 확인)."""
    import re

    from app.transfer.render import Options, export_tree
    from app.transfer.snapshot import Snapshot

    page = {"id": "p1", "type": "page", "alive": True, "properties": {"title": [["보고"]]}, "content": ["a", "b"]}
    kids = [
        {"id": "a", "type": "text", "properties": {"title": [["1) 첫째\n2) 둘째"]]}},
        {"id": "b", "type": "code", "properties": {"title": [["print(1)"]], "language": [["Python"]]}},
    ]
    snap = Snapshot(user_id="u", records={"block": {x["id"]: {"alive": True, "parent_id": "p1", "parent_table": "block", **x} for x in [page, *kids]}})
    snap.index()
    files, root = export_tree(snap, "p1", Options(format="html", mail=True))
    doc = dict(files)[root].decode()
    assert 'class="li"' in doc and "<pre" in doc
    assert not re.search(r"background:\s*none", doc)


def test_text_align_in_html_and_mail():
    from app.transfer.render import Options, export_tree
    from app.transfer.snapshot import Snapshot

    page = {"id": "p1", "type": "page", "alive": True, "properties": {"title": [["보고"]]}, "content": ["a", "b", "c", "d"]}
    kids = [
        {"id": "a", "type": "text", "properties": {"title": [["범례 1) 신규"]]}, "format": {"block_text_align": "right"}},
        {"id": "b", "type": "sub_header", "properties": {"title": [["제목"]]}, "format": {"block_text_align": "center"}},
        {"id": "c", "type": "quote", "properties": {"title": [["인용"]]}, "format": {"block_text_align": "right"}},
        {"id": "d", "type": "text", "properties": {"title": [["보통"]]}, "format": {"block_text_align": "bogus"}},
    ]
    snap = Snapshot(user_id="u", records={"block": {x["id"]: {"alive": True, "parent_id": "p1", "parent_table": "block", **x} for x in [page, *kids]}})
    snap.index()
    for mail in (False, True):
        files, root = export_tree(snap, "p1", Options(format="html", mail=mail))
        doc = dict(files)[root].decode()
        # 정렬된 글은 번호 항목이 있어도 내어쓰기 표로 바꾸지 않는다
        assert "범례 1) 신규" in doc and 'class="li"' not in doc
        flat = doc.replace("text-align: ", "text-align:")  # 메일은 css_inline이 띄어 쓴다
        assert flat.count("text-align:right") >= 2 and "text-align:center" in flat and "bogus" not in doc


def test_hang_lines_aligns_list_items_like_markdown():
    import re

    from app.transfer.render import hang_lines

    got = hang_lines("<b>[완료]</b><br>1) 첫째 일<br>    <b>12:00</b> 완료<br><br>10) 열째<br>끝")
    # 항목 머리와 글은 표의 두 칸: 줄이 바뀌어도, 들여 쓴 다음 줄도 글 칸 안에서 같은 위치에 선다
    items = re.findall(r'<table role="presentation" class="li".*?<td[^>]*>(.*?)</td><td[^>]*>(.*?)</td></tr></table>', got)
    assert [m for m, _ in items] == ["1)", "10)"]
    assert "첫째 일" in items[0][1] and "<b>12:00</b> 완료" in items[0][1]
    assert got.startswith('<p class="ln" style="margin:0;font-size:12px"><b>[완료]</b></p>')
    assert got.endswith('<p class="ln" style="margin:0;font-size:12px">끝</p>') and "&nbsp;" in got
    # 둘레 표의 테두리·여백이 안쪽 칸에 번지지 않게 0으로 준다
    assert "padding:0;border:0;height:auto" in got
    # 항목이 없거나, 태그가 줄을 넘나들면 그대로 둔다
    assert hang_lines("그냥 글<br>둘째 줄") is None
    assert hang_lines("<b>1) 굵게<br>이어짐</b>") is None


def test_mail_html_draws_blocks_with_tables_for_outlook():
    """Outlook PC(워드 엔진)는 div 상자·flex·input·rgba·표 margin을 무시해서, 메일은 블록 상자를 표 칸으로 그린다(Word로 확인)."""
    import re

    from app.transfer.render import Options, _list_marker, _solid, export_tree
    from app.transfer.snapshot import Snapshot

    ids = ["d1", "d2", "q", "c", "cd", "hr", "b1", "n1"]
    page = {"id": "p1", "type": "page", "alive": True, "properties": {"title": [["보고"]]}, "content": ids}
    kids = [
        {"id": "d1", "type": "to_do", "properties": {"title": [["끝냄"]], "checked": [["Yes"]]}},
        {"id": "d2", "type": "to_do", "properties": {"title": [["남음"]]}},
        {"id": "q", "type": "quote", "properties": {"title": [["인용"]]}},
        {"id": "c", "type": "callout", "properties": {"title": [["안내"]]}, "format": {"block_color": "blue_background"}},
        {"id": "cd", "type": "code", "properties": {"title": [["x = 1"]], "language": [["Python"]]}},
        {"id": "hr", "type": "divider", "properties": {}},
        {"id": "b1", "type": "bulleted_list", "properties": {"title": [["점"]]}},
        {"id": "n1", "type": "numbered_list", "properties": {"title": [["번호"]]}},
    ]
    snap = Snapshot(user_id="u", records={"block": {x["id"]: {"alive": True, "parent_id": "p1", "parent_table": "block", **x} for x in [page, *kids]}})
    snap.index()
    files, root = export_tree(snap, "p1", Options(format="html", mail=True))
    doc = dict(files)[root].decode()
    for gone in ("<input", "<blockquote", "<hr", "<figure", "<ul", "<ol", "display: flex", "rgba("):
        assert gone not in doc, gone
    assert not re.search(r"background:\s*none", doc)
    assert "✓" in doc and "line-through" in doc  # 끝낸 일: 체크 표시와 취소선
    assert "border-left: 3px solid" in doc.replace("border-left:3px solid", "border-left: 3px solid")  # 인용 막대
    assert "rgb(232,245,254)" in doc.replace(" ", "")  # 콜아웃 바탕은 블록 색(앱의 파랑 배경)
    assert "Python" in doc and "x = 1" in doc
    assert [_list_marker("numbered_list", n, lv, None) for n, lv in ((2, 0), (2, 1), (4, 2))] == ["2.", "b.", "iv."]
    assert "◦" in _list_marker("bulleted_list", 1, 1, None) and "▪" in _list_marker("bulleted_list", 1, 0, "square")
    assert _solid("color:rgba(55,53,47,.65)") == "color:rgb(125,124,120)"


def test_mail_font_is_malgun_gothic_without_web_font():
    """메일 글꼴은 맑은 고딕 고정: 웹 글꼴 link가 있으면 Outlook PC(Word)가 영문·숫자만 Pretendard로 바꿔 글꼴이 섞인다."""
    from app.automations.handlers import _mail_document
    from app.transfer.render import MAIL_FONT

    doc = _mail_document("제목", "", "<html><body><p>본문</p></body></html>")
    assert "<link" not in doc and "Pretendard" not in doc
    assert MAIL_FONT.startswith('"맑은 고딕"')


def test_mail_block_color_on_headings_and_text():
    """제목·문단의 블록 색: 배경색은 색 칸(앱 색), 글자색은 요소에. Outlook PC가 rgba를 버려서 rgb로."""
    import re

    from app.transfer.render import Options, export_tree
    from app.transfer.snapshot import Snapshot

    page = {"id": "p1", "type": "page", "alive": True, "properties": {"title": [["보고"]]}, "content": ["h", "t", "r"]}
    kids = [
        {"id": "h", "type": "sub_header", "properties": {"title": [["파란 제목"]]}, "format": {"block_color": "blue_background"}},
        {"id": "t", "type": "text", "properties": {"title": [["주황 바탕 글"]]}, "format": {"block_color": "orange_background"}},
        {"id": "r", "type": "text", "properties": {"title": [["빨간 글"]]}, "format": {"block_color": "red"}},
    ]
    snap = Snapshot(user_id="u", records={"block": {x["id"]: {"alive": True, "parent_id": "p1", "parent_table": "block", **x} for x in [page, *kids]}})
    snap.index()
    files, root = export_tree(snap, "p1", Options(format="html", mail=True))
    doc = dict(files)[root].decode().replace(" ", "")
    # rgba(224,242,254,.75) → rgb(232,245,254), rgba(255,237,213,.75) → rgb(255,242,224)
    assert "background:rgb(232,245,254)" in doc and "background:rgb(255,242,224)" in doc
    assert "color:rgb(225,29,72)" in doc
    assert re.search(r"<h2style=\"[^\"]*margin:0\">", doc)  # 배경색 제목은 색 칸 안에서 여백 없이


def test_mail_block_color_on_every_block():
    """목록·토글 등 모든 블록의 색: 글자색은 하위 블록까지 물려주고(앱의 nc-block-color처럼), 배경색은 블록 전체 색 칸."""
    from app.transfer.render import Options, export_tree
    from app.transfer.snapshot import Snapshot

    page = {"id": "p1", "type": "page", "alive": True, "properties": {"title": [["보고"]]}, "content": ["l", "g", "q"]}
    recs = [
        page,
        {"id": "l", "type": "bulleted_list", "properties": {"title": [["빨간 항목"]]}, "format": {"block_color": "red"}, "content": ["lc"]},
        {"id": "lc", "type": "bulleted_list", "parent_id": "l", "properties": {"title": [["물려받은 항목"]]}},
        {"id": "g", "type": "toggle", "properties": {"title": [["초록 토글"]]}, "format": {"block_color": "green_background"}, "content": ["gc"]},
        {"id": "gc", "type": "text", "parent_id": "g", "properties": {"title": [["토글 안"]]}},
        {"id": "q", "type": "quote", "properties": {"title": [["보라 인용"]]}, "format": {"block_color": "purple"}},
    ]
    snap = Snapshot(user_id="u", records={"block": {x["id"]: {"alive": True, "parent_id": "p1", "parent_table": "block", **x} for x in recs}})
    snap.index()
    files, root = export_tree(snap, "p1", Options(format="html", mail=True))
    doc = dict(files)[root].decode().replace(" ", "")
    red = "color:rgb(225,29,72)"
    assert doc.count(red) >= 2 and doc.index(red) < doc.index("빨간항목") < doc.index("물려받은항목")
    assert doc.rindex(red) < doc.index("물려받은항목")  # 하위 항목도 빨간 글
    green = "background:rgb(220,251,236)"  # rgba(209,250,229,.75)
    assert green in doc and doc.index(green) < doc.index("초록토글") < doc.index("토글안")
    assert "color:rgb(124,58,237)" in doc  # 보라 글자


def test_mail_collapsed_toggles_hide_content():
    """멘션 메일: open_toggles에 없는 토글·토글 제목은 제목만, 있는 것은 내용까지. None이면 모두 펼침."""
    from app.transfer.render import Options, export_tree
    from app.transfer.snapshot import Snapshot

    recs = [
        {"id": "p1", "type": "page", "properties": {"title": [["보고"]]}, "content": ["a", "b", "h"]},
        {"id": "a", "type": "toggle", "properties": {"title": [["펼친토글"]]}, "content": ["ac"]},
        {"id": "ac", "type": "text", "parent_id": "a", "properties": {"title": [["보이는내용"]]}},
        {"id": "b", "type": "toggle", "properties": {"title": [["접힌토글"]]}, "content": ["bc"]},
        {"id": "bc", "type": "text", "parent_id": "b", "properties": {"title": [["숨은내용"]]}},
        {"id": "h", "type": "sub_header", "properties": {"title": [["토글제목"]]}, "format": {"toggleable": True}, "content": ["hc"]},
        {"id": "hc", "type": "text", "parent_id": "h", "properties": {"title": [["제목안내용"]]}},
    ]
    snap = Snapshot(user_id="u", records={"block": {x["id"]: {"alive": True, "parent_id": "p1", "parent_table": "block", **x} for x in recs}})
    snap.index()

    def mail(open_toggles):
        files, root = export_tree(snap, "p1", Options(format="html", mail=True, open_toggles=open_toggles))
        return dict(files)[root].decode()

    doc = mail(frozenset({"a"}))
    assert "보이는내용" in doc and "접힌토글" in doc and "토글제목" in doc
    assert "숨은내용" not in doc and "제목안내용" not in doc
    assert doc.index("▼") < doc.index("펼친토글") < doc.index("▶") < doc.index("접힌토글")
    every = mail(None)
    assert "숨은내용" in every and "제목안내용" in every and "▶" not in every
