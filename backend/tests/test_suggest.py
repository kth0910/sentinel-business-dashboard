# frontend/packages/shared/test/richtextSuggest.test.ts의 "commenters may only change text through their own suggestions"·
# "format suggestions apply on accept and vanish on reject" 일부를 옮긴 테스트.
from app.records.suggest import (
    accept_suggestion,
    is_suggestion_only_edit,
    reject_suggestion,
    summarize_suggestion,
    suggestion_text,
)

BEFORE = [["Final paragraph."]]
TYPED = [["Final paragraph."], [" Suggested", [["si", "me1"]]]]


def test_suggestion_only_edit():
    owns = lambda i: i == "me1"  # noqa: E731
    assert is_suggestion_only_edit(BEFORE, TYPED, owns)
    assert not is_suggestion_only_edit(BEFORE, [["Final paragraph!"]], owns)
    assert not is_suggestion_only_edit(TYPED, accept_suggestion(TYPED, "me1"), owns)
    assert is_suggestion_only_edit(TYPED, reject_suggestion(TYPED, "me1"), owns)
    assert not is_suggestion_only_edit(TYPED, reject_suggestion(TYPED, "me1"), lambda i: False)
    assert not is_suggestion_only_edit(BEFORE, [["Final", [["b"]]], [" paragraph."]], owns)


def test_summarize_and_text():
    fmt = summarize_suggestion([["make this "], ["bold", [["sa", "me4", ["b"]]]]], "me4")
    assert fmt["kind"] == "format" and fmt["target"] == "bold"
    assert suggestion_text(fmt) == "서식: “bold”"
    rep = summarize_suggestion([["a"], ["b", [["sr", "x"]]], ["c", [["si", "x"]]]], "x")
    assert rep["kind"] == "replace"
    assert suggestion_text(rep) == "바꾸기: “b” → “c”"
    assert suggestion_text(summarize_suggestion([["a"]], "x")) == "편집 제안"


def test_accept_reject():
    assert accept_suggestion(TYPED, "me1") == [["Final paragraph. Suggested"]]
    assert reject_suggestion(TYPED, "me1") == BEFORE
    bold = [["make this "], ["bold", [["sa", "me4", ["b"]]]]]
    assert accept_suggestion(bold, "me4") == [["make this "], ["bold", [["b"]]]]
    assert reject_suggestion(bold, "me4") == [["make this bold"]]
