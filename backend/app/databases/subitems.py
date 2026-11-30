"""하위 항목(sub-item)과 관계 값 규칙: 원본 shared/database/subitems.ts·shared/relation/index.ts를 옮긴 순수 함수.

DB를 열지 않고 입력 dict를 바꾸지도 않는다. 하위 항목은 한 컬렉션 안의 자기 관계 쌍이다:
collection.format.subitem_property가 "하위 항목"(자식), 그 쌍방향 짝(schema[...].property)이 "상위 항목"(부모, 하나)이다.
"""
from collections.abc import Callable
from dataclasses import dataclass

# 이보다 깊은 중첩은 거절한다.
SUBITEM_MAX_DEPTH = 10


@dataclass(frozen=True)
class SubitemConfig:
    # "하위 항목" 관계(자식)
    property: str
    # "상위 항목" 관계(부모, 하나)
    inverse: str


def relation_ids(row: dict | None, prop_id: str) -> list[str]:
    """원본 relIds(subitems.ts)·relationIdsOf: 관계 값의 `["p", id, ...]` 주석에서 id를 순서대로 모은다."""
    props = row.get("properties") if isinstance(row, dict) else None
    value = props.get(prop_id) if isinstance(props, dict) else None
    out: list[str] = []
    for d in value if isinstance(value, list) else []:
        anns = d[1] if isinstance(d, list) and len(d) > 1 and isinstance(d[1], list) else []
        for a in anns:
            if isinstance(a, list) and len(a) > 1 and a[0] == "p" and isinstance(a[1], str):
                out.append(a[1])
    return out


def subitem_config_of(collection: dict | None) -> SubitemConfig | None:
    """원본 subitemConfigOf: 기능이 켜져 있고 관계 쌍이 온전하면 설정, 아니면 None."""
    if not isinstance(collection, dict):
        return None
    fmt = collection.get("format")
    pid = fmt.get("subitem_property") if isinstance(fmt, dict) else None
    if not pid:
        return None
    schema = collection.get("schema")
    schema = schema if isinstance(schema, dict) else {}
    p = schema.get(pid)
    if not isinstance(p, dict) or p.get("type") != "relation":
        return None
    pointer = p.get("collection_pointer")
    target = pointer.get("id") if isinstance(pointer, dict) else None
    if target is None:
        target = p.get("collection_id")
    if target != collection.get("id"):
        return None
    inverse = p.get("property")
    if not inverse or inverse == pid:
        return None
    inv = schema.get(inverse)
    if not isinstance(inv, dict) or inv.get("type") != "relation":
        return None
    return SubitemConfig(property=pid, inverse=inverse)


def parent_id_of(row: dict | None, cfg: SubitemConfig) -> str | None:
    """원본 parentIdOf: 행의 상위 항목 id(상위 항목 관계의 첫 id, 자기 자신은 제외)."""
    rid = row.get("id") if isinstance(row, dict) else None
    return next((i for i in relation_ids(row, cfg.inverse) if i != rid), None)


def child_ids_of(row: dict | None, cfg: SubitemConfig) -> list[str]:
    """원본 childIdsOf: 행에 저장된 하위 항목 id들(자기 자신은 제외)."""
    rid = row.get("id") if isinstance(row, dict) else None
    return [i for i in relation_ids(row, cfg.property) if i != rid]


def parent_map(rows: list[dict], cfg: SubitemConfig) -> dict[str, str]:
    """원본 parentMap: 행 집합 안의 부모 조회표. 없는 부모는 무시하고 순환은 끊는다(순환에 든 행은 최상위가 된다)."""
    ids = {r["id"] for r in rows}
    parent: dict[str, str] = {}
    for r in rows:
        p = parent_id_of(r, cfg)
        if p and p in ids:
            parent[r["id"]] = p
    # 순환 끊기: 모든 행에서 위로 올라가 자기 자신에 닿으면 그 행은 부모 링크를 잃는다
    for r in rows:
        seen = {r["id"]}
        cur = parent.get(r["id"])
        for _ in range(len(rows) + 1):
            if not cur:
                break
            if cur in seen:
                del parent[r["id"]]
                break
            seen.add(cur)
            cur = parent.get(cur)
    return parent


def descendant_ids(root_ids: list[str], parent: dict[str, str]) -> list[str]:
    """원본 descendantIds: 부모 링크로 본 root_ids의 모든 후손 id(깊이 우선, 순환에 안전)."""
    children: dict[str, list[str]] = {}
    for c, p in parent.items():
        children.setdefault(p, []).append(c)
    out: list[str] = []
    seen = set(root_ids)
    stack = list(root_ids)
    while stack:
        cur = stack.pop()
        for c in children.get(cur, []):
            if c in seen:
                continue
            seen.add(c)
            out.append(c)
            stack.append(c)
    return out


def subitem_link_problem(
    child_id: str,
    parent_id: str,
    parent_of: Callable[[str], str | None],
    height_of: Callable[[str], int],
) -> str | None:
    """원본 subitemLinkProblem: parent_id를 child_id의 부모로 삼을 때의 문제(없으면 None).

    parent_of(id)는 현재 부모 링크, height_of(id)는 그 행 아래 하위 트리의 깊이(0 = 잎).
    """
    if child_id == parent_id:
        return "An item cannot contain itself."
    depth = 1
    seen: set[str] = set()
    cur: str | None = parent_id
    while cur:
        if cur == child_id:
            return "This would make a cycle. An item cannot sit beneath one of its descendants."
        if cur in seen:
            break
        seen.add(cur)
        depth += 1
        if depth > SUBITEM_MAX_DEPTH + 1:
            break
        cur = parent_of(cur)
    if depth - 1 + height_of(child_id) >= SUBITEM_MAX_DEPTH + 1:
        return f"Sub-items support at most {SUBITEM_MAX_DEPTH} nested levels. Remove a level and try again."
    return None


def encode_relation(ids: list[str], space_id: str | None = None) -> list:
    """원본 encodeRelation: [["‣",[["p",id,spaceId]]],[","],["‣",[["p",id2,spaceId]]]]."""
    out: list = []
    for i, rid in enumerate(ids):
        if i:
            out.append([","])
        out.append(["‣", [["p", rid, space_id] if space_id else ["p", rid]]])
    return out
