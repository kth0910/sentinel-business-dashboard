"""가져오기 RPC(원본 import.ts의 importFiles·previewCsv·mergeCsv)."""
import io
import zipfile

import pytest

from app.records.seed import space_view_of
from app.records.store import children_of, get_record
from app.transfer import imports, limits
from tests.db_fixtures import add_permissions, create_database, dbws, set_fields, text  # noqa: F401
from tests.file_fixtures import PNG_1PX, upload, upload_dir  # noqa: F401
from tests.members_fixtures import as_user, call, hooks, mws  # noqa: F401
from tests.test_apply_changes import title_of


@pytest.fixture(autouse=True)
def _fresh_limits():
    limits.reset_limits()
    yield
    limits.reset_limits()


def _zip(files: dict[str, bytes | str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data.encode() if isinstance(data, str) else data)
    return buf.getvalue()


async def _up(client, space_id, data: bytes | str, name: str, mime: str = "text/plain") -> dict:
    res = await upload(client, data.encode() if isinstance(data, str) else data, name=name, type=mime, space_id=space_id)
    assert res.status_code == 200, res.text
    return {"name": name, "url": res.json()["url"]}


async def _kids(db, block_id: str) -> list[dict]:
    b = await get_record(db, "block", block_id)
    return [await get_record(db, "block", c) for c in b.get("content") or []]


async def test_import_markdown_to_private(client, db, dbws, upload_dir):
    w = dbws
    md = await _up(client, w["space"], "# 회의록\n\n- **결정**: 출시\n- [ ] 할 일\n\n[악성](javascript:alert(1))\n", "회의.md")
    csv = await _up(client, w["space"], "이름,수량,완료\n사과,3,yes\n배,5,no\n", "과일.csv", "text/csv")
    res = await call(client, "importFiles", {"spaceId": w["space"], "parent": {"kind": "private"}, "files": [md, csv]})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["pages"] == 1 and body["databases"] == 1 and len(body["pageIds"]) == 2
    page_id, db_id = body["pageIds"]
    sv = await space_view_of(db, w["u1"], w["space"])
    assert sv["private_pages"][:2] == [page_id, db_id]
    page = await get_record(db, "block", page_id)
    assert title_of(page) == "회의록" and page["parent_table"] == "space"
    assert page["permissions"][0]["user_id"] == w["u1"] and page["permissions"][0]["role"] == "editor"
    kids = await _kids(db, page_id)
    assert [k["type"] for k in kids] == ["bulleted_list", "to_do", "text"]
    assert kids[0]["properties"]["title"][0] == ["결정", [["b"]]]
    assert "javascript" not in str(kids[2])
    dblock = await get_record(db, "block", db_id)
    col = await get_record(db, "collection", dblock["collection_id"])
    types = sorted(p["type"] for p in col["schema"].values())
    assert types == ["checkbox", "number", "title"]
    rows = [r for r in await children_of(db, "block", col["id"]) if r.get("parent_table") == "collection"]
    assert sorted(title_of(r) for r in rows) == ["배", "사과"]
    assert page_id in body["recordMap"]["block"]


async def test_import_zip_with_images_under_page(client, db, dbws, upload_dir):
    w = dbws
    h = "0123456789abcdef0123456789abcdef"
    data = _zip({
        f"홈 {h}.md": f"# 홈\n\n![그림](홈%20{h}/pic.png)\n\n![가짜](홈%20{h}/fake.png)\n\n[하위](홈%20{h}/하위%20{h}.md)\n",
        f"홈 {h}/pic.png": PNG_1PX,
        f"홈 {h}/fake.png": b"<html><script>alert(1)</script>",
        f"홈 {h}/하위 {h}.md": "하위 본문",
    })
    z = await _up(client, w["space"], data, "내보내기.zip", "application/zip")
    first = (await _kids(db, w["private"]))
    res = await call(client, "importFiles", {"spaceId": w["space"], "files": [z],
                                             "parent": {"kind": "page", "pageId": w["private"],
                                                        "afterBlockId": first[0]["id"] if first else None}})
    assert res.status_code == 200, res.text
    nid = res.json()["pageIds"][0]
    content = (await get_record(db, "block", w["private"]))["content"]
    assert nid in content
    kids = await _kids(db, nid)
    assert [k["type"] for k in kids] == ["image", "page"]  # 그림이 아닌 바이트는 버린다
    src = kids[0]["properties"]["source"][0][0]
    assert src.startswith("/files/") and src.endswith("/pic.png")
    # 저장된 그림은 가져온 사람의 파일, 공개(비공개 아님) 파일
    from app.files.rules import file_id_from_url
    from app.files.store import file_row
    row = await file_row(db, file_id_from_url(src))
    assert row["user_id"] == w["u1"] and row["mime"] == "image/png" and not row["private"]
    assert title_of(kids[1]) == "하위"


async def test_import_notion_zip_linked_database_is_inline(client, db, dbws, upload_dir):
    """지금 노션 내보내기(ID 없는 하위 폴더): 링크 자리의 데이터베이스는 페이지 안 표(collection_view)로."""
    w = dbws
    h = "0123456789abcdef0123456789abcdef"
    data = _zip({
        f"홈 {h}.md": f"# 홈\n\n[목록](%ED%99%88/%EB%AA%A9%EB%A1%9D%20{h}.csv)\n",
        f"홈/목록 {h}.csv": "이름\n가\n",
        f"홈/목록 {h}_all.csv": "이름,수\n가,1\n",
    })
    z = await _up(client, w["space"], data, "내보내기.zip", "application/zip")
    res = await call(client, "importFiles", {"spaceId": w["space"], "parent": {"kind": "private"}, "files": [z]})
    assert res.status_code == 200, res.text
    kids = await _kids(db, res.json()["pageIds"][0])
    assert [k["type"] for k in kids] == ["collection_view"]
    col = await get_record(db, "collection", kids[0]["collection_id"])
    assert col["name"] == [["목록"]] and len(col["schema"]) == 2 and kids[0]["view_ids"]


async def test_import_rules(client, db, dbws, upload_dir, monkeypatch):
    w = dbws
    md = await _up(client, w["space"], "본문", "a.md")
    priv = {"kind": "private"}

    async def imp(files, parent=priv, space=None):
        return await call(client, "importFiles", {"spaceId": space or w["space"], "parent": parent, "files": files})

    assert (await imp([])).status_code == 400
    assert (await imp([md] * 21)).status_code == 400
    png = await _up(client, w["space"], PNG_1PX, "a.png", "image/png")
    res = await imp([png])
    assert res.status_code == 400 and "형식" in res.json()["message"]
    bad = await _up(client, w["space"], b"PK\x03\x04garbage", "b.zip", "application/zip")
    res = await imp([bad])
    assert res.status_code == 400 and "b.zip" in res.json()["message"]
    assert (await imp([{"name": "x.md", "url": "/files/00000000-0000-0000-0000-000000000000/x.md"}])).status_code == 404
    assert (await imp([md], space="nope")).status_code == 403
    # 다른 사람이 올린 파일은 가져올 수 없다
    await as_user(client, "kim@example.com")
    assert (await imp([md])).status_code == 404
    # 편집할 수 없는 페이지 아래로는 안 됨(홍길동의 개인 페이지)
    mine = await _up(client, w["space"], "김철수 글", "k.md")
    assert (await imp([mine], parent={"kind": "page", "pageId": w["private"]})).status_code == 403
    # 가져오기 횟수 제한
    monkeypatch.setattr(imports, "IMPORT_LIMIT", 2)
    assert (await imp([mine, mine])).status_code == 200
    assert (await imp([mine])).status_code == 429


async def test_import_too_large(client, db, dbws, upload_dir, monkeypatch):
    w = dbws
    monkeypatch.setattr(imports, "MAX_BLOCKS", 5)
    md = await _up(client, w["space"], "가\n\n나\n\n다\n\n라\n\n마\n\n바\n\n사", "a.md")
    res = await call(client, "importFiles", {"spaceId": w["space"], "parent": {"kind": "private"}, "files": [md]})
    assert res.status_code == 413
    big = await _up(client, w["space"], "a\n" + "x\n" * 10_001, "big.csv", "text/csv")
    res = await call(client, "importFiles", {"spaceId": w["space"], "parent": {"kind": "private"}, "files": [big]})
    assert res.status_code == 413 and "10,000" in res.json()["message"]


async def test_preview_and_merge_csv(client, db, dbws, upload_dir):
    w = dbws
    schema = {"title": {"name": "이름", "type": "title"},
              "st": {"name": "상태", "type": "select", "options": [{"id": "o1", "value": "진행", "color": "blue"}]},
              "num": {"name": "수량", "type": "number"}}
    d = await create_database(client, w["space"], w["private"], schema=schema, rows=[{"title": "기존"}])
    f = await _up(client, w["space"], "이름,상태,수량,메모\n가,진행,1\n나,완료,2,새 메모\n,,,\n", "합칠.csv", "text/csv")
    res = await call(client, "previewCsv", {"spaceId": w["space"], "url": f["url"], "name": f["name"], "blockId": d["block"]})
    assert res.status_code == 200, res.text
    p = res.json()
    assert [c["name"] for c in p["columns"]] == ["이름", "상태", "수량", "메모"] and p["rows"] == 2  # 빈 줄은 뺀다
    assert p["columns"][2]["type"] == "number" and p["columns"][1]["samples"] == ["진행", "완료"]
    assert {x["id"] for x in p["target"]["properties"]} == {"title", "st", "num"}
    res = await call(client, "mergeCsv", {"blockId": d["block"], "url": f["url"], "name": f["name"], "mapping": {"3": "new"}})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["added"] == 2 and body["newProperties"] == ["메모"]
    col = await get_record(db, "collection", d["collection"])
    memo = next(pid for pid, pr in col["schema"].items() if pr["name"] == "메모")
    assert [o["value"] for o in col["schema"]["st"]["options"]] == ["진행", "완료"]
    view = await get_record(db, "collection_view", d["view"])
    assert memo in [x["property"] for x in view["format"]["table_properties"]]
    rows = {title_of(r): r for r in await children_of(db, "block", col["id"]) if r.get("parent_table") == "collection"}
    assert set(rows) == {"기존", "가", "나"}
    assert rows["나"]["properties"]["num"] == [["2"]] and rows["나"]["properties"][memo] == [["새 메모"]]
    # 짝 지정: 메모 열을 건너뛰고 수량 열을 제목으로
    res = await call(client, "mergeCsv", {"blockId": d["block"], "url": f["url"], "name": f["name"],
                                          "mapping": {"0": "skip", "2": "title", "3": "skip"}})
    assert res.status_code == 200 and res.json()["newProperties"] == []


async def test_merge_csv_hidden_property(client, db, dbws, upload_dir):
    """속성 권한으로 가린 속성은 미리 보기에 나오지 않고, 이름·짝 지정으로도 거기에 쓰지 못한다."""
    w = dbws
    schema = {"title": {"name": "이름", "type": "title"},
              "pay": {"name": "급여", "type": "number", "property_permissions": {"default_access": "none"}}}
    d = await create_database(client, w["space"], w["private"], schema=schema)
    await add_permissions(db, d["block"], {"type": "user_permission", "user_id": w["u2"], "role": "read_and_write"})
    await as_user(client, "kim@example.com")
    f = await _up(client, w["space"], "이름,급여\n가,100\n", "a.csv", "text/csv")
    res = await call(client, "previewCsv", {"spaceId": w["space"], "url": f["url"], "name": "a.csv", "blockId": d["block"]})
    assert res.status_code == 200, res.text
    assert [p["id"] for p in res.json()["target"]["properties"]] == ["title"]
    res = await call(client, "mergeCsv", {"blockId": d["block"], "url": f["url"], "name": "a.csv", "mapping": {"1": "pay"}})
    assert res.status_code == 200, res.text
    col = await get_record(db, "collection", d["collection"])
    assert col["schema"]["pay"] == schema["pay"]  # 가린 속성 정의는 그대로
    rows = [r for r in await children_of(db, "block", col["id"]) if r.get("parent_table") == "collection"]
    assert len(rows) == 1 and "pay" not in rows[0]["properties"]
    assert "pay" not in str(res.json()["recordMap"])


async def test_merge_csv_rules(client, db, dbws, upload_dir):
    w = dbws
    d = await create_database(client, w["space"], w["private"])
    f = await _up(client, w["space"], "이름\n가\n", "a.csv", "text/csv")
    md = await _up(client, w["space"], "본문", "a.md")
    assert (await call(client, "mergeCsv", {"blockId": w["private"], "url": f["url"], "name": "a.csv"})).status_code == 400
    assert (await call(client, "mergeCsv", {"blockId": d["block"], "url": md["url"], "name": "a.md"})).status_code == 400
    empty = await _up(client, w["space"], "이름\n", "e.csv", "text/csv")
    assert (await call(client, "mergeCsv", {"blockId": d["block"], "url": empty["url"], "name": "e.csv"})).status_code == 400
    # 김철수: 볼 수 없는 데이터베이스는 404, 읽기만 되면 403
    await as_user(client, "kim@example.com")
    kf = await _up(client, w["space"], "이름\n가\n", "k.csv", "text/csv")
    assert (await call(client, "mergeCsv", {"blockId": d["block"], "url": kf["url"], "name": "k.csv"})).status_code == 404
    await add_permissions(db, w["private"], {"type": "user_permission", "user_id": w["u2"], "role": "reader"})
    assert (await call(client, "mergeCsv", {"blockId": d["block"], "url": kf["url"], "name": "k.csv"})).status_code == 403
    # 남이 올린 CSV는 미리 보기도 안 됨
    res = await call(client, "previewCsv", {"spaceId": w["space"], "url": f["url"], "name": "a.csv"})
    assert res.status_code == 404
