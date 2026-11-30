# frontend/packages/shared/src/database/structure.test.ts의 "property access redaction"과
# "page-level rules and sub-item links"를 옮긴 테스트(아래 "옮긴 테스트" 표시)와 추가 케이스.
import copy

from app.databases.rules import (
    can_edit_database_content,
    can_restrict_property,
    create_permission_of,
    has_property_rule,
    is_database_locked,
    is_empty_property_value,
    page_access_rules_of,
    property_role_for,
    redact_row_properties,
    redact_schema,
    row_rule_role,
    schema_with_deleted,
)
from app.databases.subitems import (
    SubitemConfig,
    descendant_ids,
    encode_relation,
    parent_map,
    relation_ids,
    subitem_config_of,
    subitem_link_problem,
)

S = {
    "title": {"name": "Name", "type": "title"},
    "pay": {"name": "Salary", "type": "number", "property_permissions": {"default_access": "none"}},
    "note": {"name": "Note", "type": "text", "property_permissions": {"default_access": "schema_only"}},
    "open": {"name": "Open", "type": "text"},
}
ROW = {"id": "r", "properties": {"title": [["A"]], "pay": [["10"]], "note": [["n"]], "open": [["o"]]}}


# 옮긴 테스트
def test_hides_values_and_properties_by_role():
    before = copy.deepcopy((S, ROW))
    as_editor = redact_row_properties(ROW, S, user_id="u", database_role="read_and_write")
    assert sorted(as_editor["properties"]) == ["open", "title"]
    assert sorted(redact_schema(S, user_id="u", database_role="read_and_write")) == ["note", "open", "title"]
    assert redact_row_properties(ROW, S, user_id="u", database_role="editor") is ROW
    assert redact_schema(S, user_id="u", database_role="editor") is S
    assert (S, ROW) == before  # 입력을 바꾸지 않는다


# 옮긴 테스트
def test_masks_deleted_properties_and_drops_orphans():
    live = {"title": S["title"], "open": S["open"]}
    deleted = {"pay": {**S["pay"], "deleted_time": 1}, "note": {**S["note"], "deleted_time": 1}}
    ghost = {**ROW, "properties": {**ROW["properties"], "ghost": [["left behind"]]}}
    assert sorted(schema_with_deleted(live, deleted)) == ["note", "open", "pay", "title"]
    as_editor = redact_row_properties(ghost, live, user_id="u", database_role="read_and_write", deleted=deleted, orphans=True)
    assert sorted(as_editor["properties"]) == ["open", "title"]
    as_owner = redact_row_properties(ghost, live, user_id="u", database_role="editor", deleted=deleted, orphans=True)
    assert sorted(as_owner["properties"]) == ["note", "open", "pay", "title"]
    # 옵션이 없으면 살아 있는 스키마만 본다
    assert "pay" in redact_row_properties(ghost, live, user_id="u", database_role="read_and_write")["properties"]
    assert is_empty_property_value([]) is True
    assert is_empty_property_value([[""]]) is True
    assert is_empty_property_value([["No"]]) is False
    assert is_empty_property_value([["‣", [["u", "x"]]]]) is False
    # 바뀔 것이 없으면 받은 schema 그대로
    assert schema_with_deleted(live, None) is live
    assert schema_with_deleted(live, {"pay": None}) is live


# 옮긴 테스트
def test_knows_which_properties_can_carry_a_rule():
    assert can_restrict_property(S["title"], "title") is False
    assert can_restrict_property({"name": "ID", "type": "auto_increment_id"}, "id") is False
    assert can_restrict_property(S["open"], "open") is True
    assert can_restrict_property({"name": "Parent", "type": "relation"}, "par", ["par", "kids"]) is False
    assert has_property_rule({"name": "x", "type": "text", "property_permissions": {"default_access": "inherit", "overrides": []}}) is False


# 옮긴 테스트
def test_gives_the_widest_matching_rule_role():
    col = {
        "schema": {"own": {"name": "Owner", "type": "person"}, "cb": {"name": "Created by", "type": "created_by"}},
        "permission_rules": [
            {"id": "1", "property": "own", "role": "reader"},
            {"id": "2", "property": "cb", "role": "read_and_write"},
            {"id": "3", "property": "missing", "role": "editor"},
        ],
    }
    assert len(page_access_rules_of(col)) == 2
    r = {"id": "r", "created_by_id": "u1", "properties": {"own": [["‣", [["u", "u2"]]]]}}
    assert row_rule_role(r, col, "u1") == "read_and_write"
    assert row_rule_role(r, col, "u2") == "reader"
    assert row_rule_role(r, col, "u3") == "none"


# 옮긴 테스트
def test_refuses_self_links_loops_and_deep_trees():
    parents = {"b": "a", "c": "b"}
    parent_of = parents.get
    assert "cannot contain itself" in subitem_link_problem("a", "a", parent_of, lambda _id: 0)
    assert "cycle" in subitem_link_problem("a", "c", parent_of, lambda _id: 2).lower()
    assert subitem_link_problem("d", "c", parent_of, lambda _id: 0) is None
    deep = {f"n{i}": f"n{i - 1}" for i in range(1, 11)}
    assert subitem_link_problem("x", "n10", deep.get, lambda _id: 0) is not None


def test_property_overrides():
    pay = {
        "type": "number",
        "property_permissions": {
            "default_access": "reader",
            "overrides": [
                {"type": "user_permission", "user_id": "u2", "role": "content_only_editor"},
                {"type": "group_permission", "group_id": "g1", "role": "none"},
                {"type": "collection_property_permission", "property_info": {"property_id": "own", "type": "person"}, "role": "content_only_editor"},
            ],
        },
    }
    schema = {"pay": pay, "own": {"name": "Owner", "type": "person"}}
    row = {"id": "r", "properties": {"own": [["‣", [["u", "u3"]]]]}}
    assert property_role_for(pay, user_id="u3", database_role="reader") == "reader"
    assert property_role_for(pay, user_id="u2", database_role="reader") == "content_only_editor"
    assert property_role_for(pay, user_id="u4", database_role="reader", group_ids=["g1"]) == "none"
    assert property_role_for(pay, user_id="u3", database_role="reader", row=row, schema=schema) == "content_only_editor"
    assert property_role_for(pay, user_id="u9", database_role="reader", row=row, schema=schema) == "reader"
    assert property_role_for(pay, user_id="u3", database_role="editor") == "editor"
    assert property_role_for(pay, user_id="u3", database_role="none", row_role="none", row=row, schema=schema) == "none"
    inherit = {"type": "text", "property_permissions": {"default_access": "inherit", "overrides": [{"type": "user_permission", "user_id": "x", "role": "none"}]}}
    assert property_role_for(inherit, user_id="u1", database_role="comment_only") == "comment_only"


def test_create_permission_of():
    entry = {"type": "space_permission", "role": "none", "can_create_pages_in_collection": True}
    block = {"permissions": [entry]}
    assert create_permission_of(block, "u1", True) is entry
    assert create_permission_of(block, "u1", False) is None
    assert create_permission_of({"permissions": [{"type": "user_permission", "user_id": "u2", "role": "reader"}]}, "u2", True) is None
    assert create_permission_of(None, "u1", True) is None


def test_lock_and_content_roles():
    assert is_database_locked({"format": {"block_locked": True}}) is True
    assert is_database_locked({"format": {}}) is False
    assert can_edit_database_content("content_only_editor") is True
    assert can_edit_database_content("comment_only") is False
    assert can_edit_database_content("read_and_write") is True


def _row(rid, parent=None):
    props = {"par": encode_relation([parent])} if parent else {}
    return {"id": rid, "properties": props}


def test_subitem_config_and_tree():
    col = {
        "id": "c",
        "schema": {
            "kids": {"type": "relation", "collection_id": "c", "property": "par"},
            "par": {"type": "relation", "collection_id": "c", "property": "kids"},
        },
        "format": {"subitem_property": "kids"},
    }
    cfg = subitem_config_of(col)
    assert cfg == SubitemConfig("kids", "par")
    other = copy.deepcopy(col)
    other["schema"]["kids"]["collection_id"] = "elsewhere"
    assert subitem_config_of(other) is None
    rows = [_row("a"), _row("b", "a"), _row("c", "b"), _row("x", "y"), _row("y", "x")]
    pm = parent_map(rows, cfg)
    assert pm["b"] == "a" and pm["c"] == "b"
    assert not ("x" in pm and "y" in pm)  # 순환은 끊긴다
    assert set(descendant_ids(["a"], pm)) == {"b", "c"}


def test_encode_relation():
    value = encode_relation(["a", "b"], "s")
    assert value == [["‣", [["p", "a", "s"]]], [","], ["‣", [["p", "b", "s"]]]]
    assert relation_ids({"id": "r", "properties": {"k": value}}, "k") == ["a", "b"]
    assert encode_relation(["a"]) == [["‣", [["p", "a"]]]]
