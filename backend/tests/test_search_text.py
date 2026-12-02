# 원본 apps/server/test/search-export-access.test.ts "Quick Find query syntax"의 searchTerms 단언을 옮긴 테스트와
# 추가 케이스(한국어 따옴표·중복·상한, 검색 글자·색인 줄·LIKE 패턴).
from app.search.text import clean, index_rows, like_pattern, search_terms, searchable_text


def test_search_terms():
    # 옮긴 것
    assert search_terms('foo "bar baz" qux') == ["foo", "bar baz", "qux"]
    assert search_terms('"unterminated phrase') == ["unterminated phrase"]
    # 추가
    assert search_terms("“주간 회의” 매출") == ["주간 회의", "매출"]
    assert search_terms("Apple apple APPLE") == ["Apple"]
    assert len(search_terms(" ".join(f"w{i}" for i in range(13)))) == 12
    assert search_terms("   ") == []
    assert search_terms('""') == []


def test_searchable_text_plain_and_mentions():
    rt = [["주간 "], ["‣", [["u", "u1"]]], [" 회의 "], ["‣", [["p", "x"]]], ["록"]]
    assert clean(searchable_text(rt)) == "주간 회의 록"
    assert searchable_text(None) == ""
    assert searchable_text("문자열") == ""
    assert clean(searchable_text([["가⁍나"]])) == "가 나"


def test_searchable_text_dates():
    rt = [["마감 "], ["‣", [["d", {"type": "date", "start_date": "2026-10-01"}]]]]
    out = clean(searchable_text(rt))
    for s in ("2026년 10월 1일", "10월 1일", "2026년 10월 01일", "2026.10.01.", "2026-10-01", "October 1, 2026", "Oct 1"):
        assert s in out
    odd = clean(searchable_text([["마감 "], ["‣", [["d", {"type": "date", "start_date": "2026-10"}]]]]))
    assert "2026-10" not in odd and "October" not in odd and "10월" not in odd


def test_searchable_text_groups():
    def group_name(gid, sid):
        return "@영업" if (gid, sid) == ("g1", "s1") else ""

    assert clean(searchable_text([["‣", [["g", "g1", "s1"]]], [" 확인"]], group_name=group_name)) == "@영업 확인"
    assert clean(searchable_text([["‣", [["g", "g1"]]], [" 확인"]], "s1", group_name)) == "@영업 확인"
    assert clean(searchable_text([["‣", [["g", "g9", "s1"]]], [" 확인"]], group_name=group_name)) == "확인"


def test_index_rows():
    page = {"id": "p", "type": "page", "alive": True, "properties": {"title": [["  주간   회의록 "]]}}
    assert index_rows(page) == [("page", "주간 회의록")]
    text = {"id": "t", "type": "text", "alive": True, "properties": {"title": [["본문"]]}}
    assert index_rows(text) == [("block", "본문")]
    row = {
        "id": "r",
        "type": "page",
        "parent_table": "collection",
        "alive": True,
        "properties": {
            "title": [["Alpha"]],
            "notes": [["apple pie"]],
            "tag": [["옵션"]],
            "own": [["‣", [["u", "u1"]]]],
        },
    }
    assert index_rows(row) == [("page", "Alpha"), ("prop:notes", "apple pie"), ("prop:tag", "옵션")]
    assert index_rows({**page, "alive": False}) == []
    assert index_rows({k: v for k, v in page.items() if k != "alive"}) == []
    assert index_rows({"id": "e", "type": "text", "alive": True, "properties": {}}) == []


def test_like_pattern():
    assert like_pattern("50%_a\\b") == "%50\\%\\_a\\\\b%"
