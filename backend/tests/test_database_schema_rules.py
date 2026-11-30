"""데이터베이스 쓰기 규칙 2: 속성 접근 규칙, 스키마 검사, 하위 항목, 관계 상한, 스키마 크기(원본 dbaccess.ts)."""
import time

from app.databases.subitems import encode_relation
from app.records.store import get_record, new_id
from tests.db_fixtures import add_permissions, create_database, dbws, person, set_fields, text  # noqa: F401
from tests.members_fixtures import as_user, hooks, mws  # noqa: F401
from tests.test_apply_changes import apply, op, tx

SCHEMA = {
    "title": {"name": "이름", "type": "title"},
    "pay": {"name": "급여", "type": "number", "property_permissions": {"default_access": "reader"}},
    "open": {"name": "공개", "type": "text"},
    "own": {"name": "담당", "type": "person"},
}


async def _db(client, db, w, share="read_and_write", rows=2, schema=None, fmt=None):
    d = await create_database(
        client, w["space"], w["private"], schema=schema or SCHEMA, fmt=fmt,
        rows=[{"title": f"r{i + 1}", "props": {"pay": text("100"), "open": text("o"), "own": person(w["u3"])}} for i in range(rows)],
    )
    if share:
        await add_permissions(db, d["block"], {"type": "user_permission", "user_id": w["u2"], "role": share})
    return d


async def _apply(client, *ops):
    return await apply(client, tx(*ops))


def _row(w, d, props=None, rid=None):
    rid = rid or new_id()
    return rid, op("block", rid, [], "set", {
        "id": rid, "type": "page", "properties": {"title": text("새 행"), **(props or {})}, "parent_id": d["collection"],
        "parent_table": "collection", "alive": True, "space_id": w["space"],
    }, space_id=w["space"])


def _pay_rule(*overrides):
    return {"default_access": "reader", "overrides": list(overrides)}


async def test_property_access_rule_full_access_only(client, db, dbws):
    w, sp = dbws, dbws["space"]
    d = await _db(client, db, w)
    rule_path = ["schema", "open", "property_permissions"]
    await as_user(client, "kim@example.com")
    res = await _apply(client, op("collection", d["collection"], rule_path, "set", {"default_access": "reader"}, space_id=sp))
    assert res.status_code == 403, res.text
    await as_user(client, "hong@example.com")
    res = await _apply(client, op("collection", d["collection"], rule_path, "set", {"default_access": "reader"}, space_id=sp))
    assert res.status_code == 200, res.text
    # 규칙을 못 거는 속성(제목)
    res = await _apply(client, op("collection", d["collection"], ["schema", "title", "property_permissions"], "set",
                                  {"default_access": "none"}, space_id=sp))
    assert res.status_code == 403, res.text

    def with_rules(n):
        extra = {f"x{i}": {"name": f"x{i}", "type": "text", "property_permissions": {"default_access": "reader"}} for i in range(n)}
        return {**SCHEMA, **extra}  # pay에 규칙이 있다: n개를 더한다

    res = await _apply(client, op("collection", d["collection"], ["schema"], "set", with_rules(19), space_id=sp))
    assert res.status_code == 200, res.text  # 규칙 있는 속성 20개
    res = await _apply(client, op("collection", d["collection"], ["schema"], "set", with_rules(20), space_id=sp))
    assert res.status_code == 403, res.text  # 21개


async def test_restricted_property_settings(client, db, dbws):
    w, sp = dbws, dbws["space"]
    d = await _db(client, db, w)
    await as_user(client, "kim@example.com")
    res = await _apply(client, op("collection", d["collection"], ["schema", "pay", "name"], "set", "월급", space_id=sp))
    assert res.status_code == 403, res.text
    # 규칙 없는 속성 설정은 편집자 누구나
    res = await _apply(client, op("collection", d["collection"], ["schema", "open", "name"], "set", "공개 여부", space_id=sp))
    assert res.status_code == 200, res.text
    await set_fields(db, "collection", d["collection"], schema={
        **SCHEMA, "pay": {**SCHEMA["pay"], "property_permissions": _pay_rule(
            {"type": "user_permission", "user_id": w["u2"], "role": "read_and_write"})},
    })
    res = await _apply(client, op("collection", d["collection"], ["schema", "pay", "name"], "set", "월급", space_id=sp))
    assert res.status_code == 200, res.text


async def test_restricted_values(client, db, dbws):
    w, sp = dbws, dbws["space"]
    d = await _db(client, db, w)
    r1 = d["rows"][0]
    await as_user(client, "kim@example.com")
    res = await _apply(client, op("block", r1, ["properties", "pay"], "set", text("200"), space_id=sp))
    assert res.status_code == 403, res.text
    res = await _apply(client, op("block", r1, ["properties", "title"], "set", text("바꿈"), space_id=sp))
    assert res.status_code == 200, res.text
    _, create = _row(w, d, {"pay": text("5")})
    res = await _apply(client, create)
    assert res.status_code == 403, res.text
    _, create = _row(w, d, {"pay": [[""]]})
    res = await _apply(client, create)
    assert res.status_code == 200, res.text
    await set_fields(db, "collection", d["collection"], schema={
        **SCHEMA, "pay": {**SCHEMA["pay"], "property_permissions": _pay_rule(
            {"type": "user_permission", "user_id": w["u2"], "role": "content_only_editor"})},
    })
    res = await _apply(client, op("block", r1, ["properties", "pay"], "set", text("200"), space_id=sp))
    assert res.status_code == 200, res.text


async def test_deleted_schema_rules(client, db, dbws):
    w, sp = dbws, dbws["space"]
    d = await _db(client, db, w)
    cid = d["collection"]
    no_pay = {k: v for k, v in SCHEMA.items() if k != "pay"}
    await as_user(client, "kim@example.com")
    loosened = {**SCHEMA["pay"], "property_permissions": {"default_access": "inherit"}}
    res = await _apply(client, op("collection", cid, [], "update", {"schema": no_pay, "deleted_schema": {"pay": loosened}}, space_id=sp))
    assert res.status_code == 403, res.text
    await as_user(client, "hong@example.com")
    res = await _apply(client, op("collection", cid, [], "update", {"deleted_schema": {"zz": {"name": "z", "type": "text"}}}, space_id=sp))
    assert res.status_code == 403, res.text
    res = await _apply(client, op("collection", cid, [], "update", {"schema": no_pay, "deleted_schema": {"pay": SCHEMA["pay"]}}, space_id=sp))
    assert res.status_code == 200, res.text
    # 이미 삭제된 속성의 규칙은 전체 권한만 바꾼다(스키마는 그대로)
    await as_user(client, "kim@example.com")
    res = await _apply(client, op("collection", cid, ["deleted_schema", "pay", "property_permissions"], "set",
                                  {"default_access": "inherit"}, space_id=sp))
    assert res.status_code == 403, res.text
    # 삭제된 속성의 값도 규칙을 따른다
    res = await _apply(client, op("block", d["rows"][0], ["properties", "pay"], "set", text("9"), space_id=sp))
    assert res.status_code == 403, res.text


async def test_unique_id_schema(client, db, dbws):
    w, sp = dbws, dbws["space"]
    d = await _db(client, db, w)
    cid = d["collection"]
    res = await _apply(client, op("collection", cid, ["schema", "id1"], "set", {"name": "ID", "type": "auto_increment_id", "prefix": "TASK"}, space_id=sp))
    assert res.status_code == 200, res.text
    res = await _apply(client, op("collection", cid, ["schema", "id2"], "set", {"name": "ID 2", "type": "auto_increment_id"}, space_id=sp))
    assert res.status_code == 403, res.text
    res = await _apply(client, op("collection", cid, ["schema", "id1", "type"], "set", "text", space_id=sp))
    assert res.status_code == 403, res.text
    res = await _apply(client, op("collection", cid, ["schema", "open", "type"], "set", "auto_increment_id", space_id=sp))
    assert res.status_code == 403, res.text
    res = await _apply(client, op("collection", cid, ["schema", "id1", "prefix"], "set", "1AB", space_id=sp))
    assert res.status_code == 403, res.text
    res = await _apply(client, op("collection", cid, ["schema", "id1", "prefix"], "set", "AB\n", space_id=sp))
    assert res.status_code == 403, res.text
    res = await _apply(client, op("collection", cid, ["schema", "id1", "prefix"], "set", "TSK-1", space_id=sp))
    assert res.status_code == 200, res.text


async def test_property_count_and_verification_limits(client, db, dbws):
    w, sp = dbws, dbws["space"]
    d = await _db(client, db, w)
    cid = d["collection"]
    many = {f"p{i}": {"name": f"p{i}", "type": "text"} for i in range(500)}  # title 포함 501개
    res = await _apply(client, op("collection", cid, ["schema"], "set", {"title": SCHEMA["title"], **many}, space_id=sp))
    assert res.status_code == 403, res.text
    two = {"v1": {"name": "v1", "type": "verification"}, "v2": {"name": "v2", "type": "verification"}}
    res = await _apply(client, op("collection", cid, ["schema"], "set", {**SCHEMA, **two}, space_id=sp))
    assert res.status_code == 403, res.text


def _subitem_schema(cid, sp):
    ptr = {"id": cid, "table": "collection", "spaceId": sp}
    return {
        **SCHEMA,
        "kids": {"name": "하위 항목", "type": "relation", "collection_pointer": ptr, "property": "par"},
        "par": {"name": "상위 항목", "type": "relation", "collection_pointer": ptr, "property": "kids"},
    }


async def test_subitem_rules(client, db, dbws):
    w, sp = dbws, dbws["space"]
    d = await _db(client, db, w, rows=14)
    cid = d["collection"]
    await set_fields(db, "collection", cid, schema=_subitem_schema(cid, sp), format={"subitem_property": "kids"})
    r1, r2, *chain = d["rows"]

    def par(rid, parent):
        return op("block", rid, ["properties", "par"], "set", encode_relation([parent]), space_id=sp)

    res = await _apply(client, par(r1, r1))
    assert res.status_code == 403, res.text
    res = await _apply(client, par(r1, r2))
    assert res.status_code == 200, res.text
    res = await _apply(client, par(r2, r1))
    assert res.status_code == 403, res.text
    # 자식 쪽에서 반대로 이어도 같다
    res = await _apply(client, op("block", r1, ["properties", "kids"], "set", encode_relation([r2]), space_id=sp))
    assert res.status_code == 403, res.text
    # n0…n10(11단계)은 되고, 그 아래 12번째는 안 된다
    for i in range(1, 11):
        res = await _apply(client, par(chain[i], chain[i - 1]))
        assert res.status_code == 200, (i, res.text)
    res = await _apply(client, par(chain[11], chain[10]))
    assert res.status_code == 403, res.text
    res = await _apply(client, par(chain[11], chain[9]))
    assert res.status_code == 200, res.text


async def test_relation_limit(client, db, dbws):
    w, sp = dbws, dbws["space"]
    schema = {**SCHEMA, "rel": {"name": "관계", "type": "relation", "collection_id": "other", "property": "back"}}
    d = await _db(client, db, w, schema=schema, rows=1)
    r1 = d["rows"][0]
    ids = [f"page{i}" for i in range(10_001)]
    t = time.perf_counter()
    res = await _apply(client, op("block", r1, ["properties", "rel"], "set", encode_relation(ids), space_id=sp))
    assert res.status_code == 403, res.text
    assert time.perf_counter() - t < 10
    t = time.perf_counter()
    res = await _apply(client, op("block", r1, ["properties", "rel"], "set", encode_relation(ids[:10_000]), space_id=sp))
    assert res.status_code == 200, res.text
    assert time.perf_counter() - t < 10


async def test_schema_size_limit(client, db, dbws):
    w, sp = dbws, dbws["space"]
    d = await _db(client, db, w, rows=1)
    big = {"name": "수식", "type": "formula", "formula": {"expression": "a" * 1_600_000}}
    t = time.perf_counter()
    res = await _apply(client, op("collection", d["collection"], ["schema", "f1"], "set", big, space_id=sp))
    assert res.status_code == 403, res.text
    assert time.perf_counter() - t < 10
    assert "f1" not in (await get_record(db, "collection", d["collection"]))["schema"]


async def _two_role_scenario(client, db, w, d, middle):
    """u2는 데이터베이스에서 편집 가능이지만 페이지 단위 규칙(담당=편집자)으로 r1에서는 전체 권한이다. 한 호출에서
    r1 수정(역할 기억) → middle → r1 공유 변경(전체 권한 필요)."""
    sp, r1 = w["space"], d["rows"][0]
    share = lambda uid: op("block", r1, ["permissions"], "set", [{"type": "user_permission", "user_id": uid, "role": "reader"}], space_id=sp)  # noqa: E731
    touch = lambda n: op("block", r1, ["format"], "set", {"n": n}, space_id=sp)  # noqa: E731
    await as_user(client, "kim@example.com")
    # 대조: 규칙이 살아 있으면 한 호출 안에서도 r1 공유를 바꿀 수 있다
    res = await _apply(client, touch(1), share(w["u3"]))
    assert res.status_code == 200, res.text
    res = await _apply(client, touch(2), *middle, share(w["u4"]))
    return res


async def _rule_db(client, db, w):
    d = await _db(client, db, w, rows=1)
    await set_fields(db, "collection", d["collection"], permission_rules=[{"id": "x", "property": "own", "role": "editor"}])
    await set_fields(db, "block", d["rows"][0], properties={"title": text("r1"), "own": person(w["u2"])})
    return d


async def test_schema_change_clears_role_cache(client, db, dbws):
    w, sp = dbws, dbws["space"]
    d = await _rule_db(client, db, w)
    # 담당 속성이 사람 속성이 아니게 되면 규칙이 더는 역할을 주지 않는다
    res = await _two_role_scenario(
        client, db, w, d, [op("collection", d["collection"], ["schema", "own", "type"], "set", "text", space_id=sp)],
    )
    assert res.status_code == 403, res.text


async def test_structural_flag_set_even_when_hook_allows(client, db, dbws, monkeypatch):
    import app.records.guard as guard

    w, sp = dbws, dbws["space"]
    d = await _rule_db(client, db, w)
    original = guard.database_update_decision

    async def allow_rules(g, table, before, after, keys):
        if table == "collection" and "permission_rules" in keys:
            return None  # 데이터베이스 규칙이 "허락"이라고 한 경우
        return await original(g, table, before, after, keys)

    monkeypatch.setattr(guard, "database_update_decision", allow_rules)
    res = await _two_role_scenario(
        client, db, w, d, [op("collection", d["collection"], ["permission_rules"], "set", [], space_id=sp)],
    )
    assert res.status_code == 403, res.text


# ------------------------------------------------------------------ 리뷰 보완(1차)

def _packed(ids):
    """한 항목에 "p" 주석 여러 개를 담은 관계 값."""
    return [["‣", [["p", i] for i in ids]]]


async def test_subitem_bundled_annotations_cannot_bypass_cycle(client, db, dbws):
    w, sp = dbws, dbws["space"]
    d = await _db(client, db, w, rows=2)
    cid = d["collection"]
    await set_fields(db, "collection", cid, schema=_subitem_schema(cid, sp), format={"subitem_property": "kids"})
    r1, r2 = d["rows"]
    res = await _apply(client, op("block", r1, ["properties", "par"], "set", encode_relation([r2]), space_id=sp))
    assert res.status_code == 200, res.text
    # r2를 r1의 부모 아래로 넣어 순환을 만들면서 자식 10,001개를 한 항목에 담는다
    kids = _packed([r2, *[f"x{i}" for i in range(10_000)]])
    res = await _apply(client, op("block", r1, [], "update", {"properties": {"par": encode_relation([r2]), "kids": kids}}, space_id=sp))
    assert res.status_code == 403, res.text
    r1_after = await get_record(db, "block", r1)
    assert "kids" not in r1_after["properties"]


async def test_relation_limit_counts_ids_not_items(client, db, dbws):
    w, sp = dbws, dbws["space"]
    schema = {**SCHEMA, "rel": {"name": "관계", "type": "relation", "collection_id": "other", "property": "back"}}
    d = await _db(client, db, w, schema=schema, rows=1)
    r1 = d["rows"][0]
    ids = [f"page{i}" for i in range(10_001)]
    res = await _apply(client, op("block", r1, ["properties", "rel"], "set", _packed(ids), space_id=sp))
    assert res.status_code == 403, res.text
    res = await _apply(client, op("block", r1, ["properties", "rel"], "set", _packed(ids[:10_000]), space_id=sp))
    assert res.status_code == 200, res.text


async def test_subitem_height_is_linear(client, db, dbws):
    w, sp = dbws, dbws["space"]
    n = 3000
    d = await _db(client, db, w, rows=1)
    cid = d["collection"]
    await set_fields(db, "collection", cid, schema=_subitem_schema(cid, sp), format={"subitem_property": "kids"})
    top = d["rows"][0]
    from app.records.seed import save
    mid = new_id()
    base = {"type": "page", "parent_id": cid, "parent_table": "collection", "alive": True, "space_id": sp}
    await save(db, "block", {**base, "id": mid, "properties": {"title": text("m"), "kids": encode_relation([f"g{i}" for i in range(n)])}})
    for i in range(n):
        await save(db, "block", {**base, "id": f"g{i}", "properties": {"title": text("g")}})
        await save(db, "block", {**base, "id": f"k{i}", "properties": {"title": text("k"), "kids": encode_relation([mid])}})
    await db.commit()
    t = time.perf_counter()
    res = await _apply(client, op("block", top, ["properties", "kids"], "set", encode_relation([f"k{i}" for i in range(n)]), space_id=sp))
    elapsed = time.perf_counter() - t
    assert res.status_code == 200, res.text
    assert elapsed < 8, elapsed  # 3,000 x 3,000이면 5초 넘게 걸리던 경우(요청 전체 시간, 행 읽기 포함)


async def test_recreating_deleted_restricted_property_is_blocked(client, db, dbws):
    w, sp = dbws, dbws["space"]
    d = await _db(client, db, w)
    cid = d["collection"]
    no_pay = {k: v for k, v in SCHEMA.items() if k != "pay"}
    res = await _apply(client, op("collection", cid, [], "update", {"schema": no_pay, "deleted_schema": {"pay": SCHEMA["pay"]}}, space_id=sp))
    assert res.status_code == 200, res.text
    await as_user(client, "kim@example.com")
    res = await _apply(client, op("collection", cid, ["schema", "pay"], "set", {"name": "x", "type": "number"}, space_id=sp))
    assert res.status_code == 403, res.text
    # 규칙 있는 삭제된 항목을 지우는 것도 설정 편집 권한이 필요하다
    res = await _apply(client, op("collection", cid, ["deleted_schema"], "set", {}, space_id=sp))
    assert res.status_code == 403, res.text
    await as_user(client, "hong@example.com")
    res = await _apply(client, op("collection", cid, ["deleted_schema"], "set", {}, space_id=sp))
    assert res.status_code == 200, res.text


# ------------------------------------------------------------------ 리뷰 보완(2차)

async def test_deleted_entry_cannot_be_emptied_without_settings_permission(client, db, dbws):
    w, sp = dbws, dbws["space"]
    d = await _db(client, db, w)
    cid = d["collection"]
    no_pay = {k: v for k, v in SCHEMA.items() if k != "pay"}
    res = await _apply(client, op("collection", cid, [], "update", {"schema": no_pay, "deleted_schema": {"pay": SCHEMA["pay"]}}, space_id=sp))
    assert res.status_code == 200, res.text
    await as_user(client, "kim@example.com")
    for empty in (None, {}, False, 0, ""):
        res = await _apply(client, op("collection", cid, ["deleted_schema", "pay"], "set", empty, space_id=sp))
        assert res.status_code == 403, (empty, res.text)
        assert (await get_record(db, "collection", cid))["deleted_schema"]["pay"] == SCHEMA["pay"]


async def test_many_new_children_rejected_before_reading_rows(client, db, dbws, monkeypatch):
    w, sp = dbws, dbws["space"]
    d = await _db(client, db, w, rows=2)
    cid = d["collection"]
    await set_fields(db, "collection", cid, schema=_subitem_schema(cid, sp), format={"subitem_property": "kids"})
    r1, r2 = d["rows"]
    import app.records.guard as guard

    reads = []
    original = guard.TxGuard.get

    async def counting(self, table, id):
        reads.append((table, id))
        return await original(self, table, id)

    monkeypatch.setattr(guard.TxGuard, "get", counting)
    t = time.perf_counter()
    res = await _apply(client, op("block", r2, [], "update", {"properties": {
        "title": text("r2"), "par": encode_relation([r1]), "kids": encode_relation([f"x{i}" for i in range(10_001)]),
    }}, space_id=sp))
    assert res.status_code == 403, res.text
    assert time.perf_counter() - t < 3
    assert len([r for r in reads if r[0] == "block" and str(r[1]).startswith("x")]) == 0


async def test_parent_change_cycle_with_packed_kids(client, db, dbws):
    w, sp = dbws, dbws["space"]
    d = await _db(client, db, w, rows=2)
    cid = d["collection"]
    await set_fields(db, "collection", cid, schema=_subitem_schema(cid, sp), format={"subitem_property": "kids"})
    r1, r2 = d["rows"]
    res = await _apply(client, op("block", r1, ["properties", "par"], "set", encode_relation([r2]), space_id=sp))
    assert res.status_code == 200, res.text
    # 순환을 만드는 부모 변경에 자식을 한 항목에 담아 넣어도 거절된다
    res = await _apply(client, op("block", r2, [], "update", {"properties": {
        "par": encode_relation([r1]), "kids": _packed([f"x{i}" for i in range(50)]),
    }}, space_id=sp))
    assert res.status_code == 403, res.text
