"""리치 텍스트의 제안 편집: 원본 packages/shared/src/richtextSuggest.ts 중 서버에 필요한 순수 함수만 옮긴 것.

제안은 주석으로 표시한다: ["si", 토론 ID] 제안한 삽입, ["sr", 토론 ID] 제안한 삭제,
["sa", 토론 ID, 주석] 제안한 서식 추가, ["sua", 토론 ID, 주석] 서식 제거. 제안 하나는 블록의 토론(type "suggestion")이다.
서버는 댓글 권한자가 자기 제안으로만 본문을 바꾸는지(is_suggestion_only_edit) 확인하고, 알림 문구를 만든다.
"""
import json
from collections.abc import Callable

from app.records.richtext import _is_atom, _normalize, annotations_of

SUGGESTION_KEYS = frozenset({"si", "sr", "sa", "sua", "sug"})


def _is_sug(a) -> bool:
    return bool(a) and a[0] in SUGGESTION_KEYS


def _with(text: str, anns: list) -> list:
    return [text, anns] if anns else [text]


def suggestion_ids(rt) -> list[str]:
    """원본 suggestionIds: 본문에 있는 제안 토론 ID(처음 나온 순서)."""
    out: list[str] = []
    for d in rt or []:
        for a in annotations_of(d):
            if _is_sug(a) and len(a) > 1 and isinstance(a[1], str) and a[1] not in out:
                out.append(a[1])
    return out


def accepted_view(rt) -> list:
    """원본 acceptedView: 모든 제안을 거절했을 때의 본문(제안 삽입은 빼고 제안 표시는 지운다)."""
    out: list = []
    for d in rt or []:
        anns = annotations_of(d)
        if any(a[0] == "si" for a in anns):
            continue
        out.append(_with(d[0], [a for a in anns if not _is_sug(a)]))
    return _normalize(out)


def suggestion_signature(rt, id: str) -> str:
    """원본 suggestionSignature: 제안 `id`가 하는 일(종류와 조각 글자)을 순서대로 이은 값."""
    parts: list[str] = []
    for d in rt or []:
        for a in annotations_of(d):
            if not _is_sug(a) or len(a) < 2 or a[1] != id:
                continue
            fmt = json.dumps(a[2] if len(a) > 2 else None, ensure_ascii=False, separators=(",", ":")) if a[0] in ("sa", "sua") else ""
            parts.append(f"{a[0]}:{fmt}:{d[0]}")
    return "\u0000".join(parts)


def is_suggestion_only_edit(before, after, owns: Callable[[str], bool]) -> bool:
    """원본 isSuggestionOnlyEdit: 받아들인 본문이 같고, 바뀐 제안은 모두 본인 것이어야 한다.
    자기 제안 거두기는 되고, 수락(받아들인 본문이 바뀜)은 안 된다."""
    if json.dumps(accepted_view(before), ensure_ascii=False) != json.dumps(accepted_view(after), ensure_ascii=False):
        return False
    for id in dict.fromkeys([*suggestion_ids(before), *suggestion_ids(after)]):
        if suggestion_signature(before, id) != suggestion_signature(after, id) and not owns(id):
            return False
    return True


def _map_runs(rt, fn) -> list:
    out: list = []
    for d in rt or []:
        r = fn(d, annotations_of(d))
        if r and r[0]:
            out.append(r)
    return _normalize(out)


def accept_suggestion(rt, id: str) -> list:
    """원본 acceptSuggestion: 삽입은 본문이 되고, 삭제는 지워지고, 서식은 적용된다."""
    def fn(d, anns):
        if any(a[0] == "sr" and a[1] == id for a in anns):
            return None
        nxt = [a for a in anns if not (a[0] in ("si", "sr") and a[1] == id)]
        for a in anns:
            if a[0] == "sa" and a[1] == id:
                inner = a[2]
                nxt = [x for x in nxt if not (x[0] == "sa" and x[1] == id) and x[0] != inner[0]] + [inner]
            elif a[0] == "sua" and a[1] == id:
                inner = a[2]
                nxt = [x for x in nxt if not (x[0] == "sua" and x[1] == id) and x[0] != inner[0]]
        return _with(d[0], nxt)

    return _map_runs(rt, fn)


def reject_suggestion(rt, id: str) -> list:
    """원본 rejectSuggestion: 삽입은 지워지고, 삭제·서식 표시는 떨어진다."""
    def fn(d, anns):
        if any(a[0] == "si" and a[1] == id for a in anns):
            return None
        return _with(d[0], [a for a in anns if not (_is_sug(a) and a[1] == id)])

    return _map_runs(rt, fn)


def summarize_suggestion(rt, id: str) -> dict:
    """원본 summarizeSuggestion: 제안 `id`가 바꾸는 것(원자 조각은 "@")."""
    added = removed = target = ""
    fmt = None
    unformat = False
    for d in rt or []:
        text = "@" if _is_atom(d) else d[0]
        for a in annotations_of(d):
            if len(a) < 2 or a[1] != id:
                continue
            if a[0] == "si":
                added += text
            elif a[0] == "sr":
                removed += text
            elif a[0] in ("sa", "sua"):
                fmt = a[2] if len(a) > 2 else None
                unformat = a[0] == "sua"
                target += text
    if added and removed:
        return {"kind": "replace", "added": added, "removed": removed}
    if added:
        return {"kind": "add", "added": added, "removed": removed}
    if removed:
        return {"kind": "remove", "added": added, "removed": removed}
    if fmt is not None:
        return {"kind": "unformat" if unformat else "format", "added": added, "removed": removed, "format": fmt, "target": target}
    return {"kind": "empty", "added": added, "removed": removed}


def suggestion_text(summary: dict) -> str:
    """제안 알림 본문(한국어). 인용한 글은 각 300자까지."""
    kind = summary.get("kind")
    added, removed = (summary.get("added") or "")[:300], (summary.get("removed") or "")[:300]
    if kind == "replace":
        return f"바꾸기: “{removed}” → “{added}”"
    if kind == "add":
        return f"추가: “{added}”"
    if kind == "remove":
        return f"삭제: “{removed}”"
    if kind in ("format", "unformat"):
        return f"서식: “{(summary.get('target') or '')[:300]}”"
    return "편집 제안"
