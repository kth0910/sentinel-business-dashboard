# 링크 미리보기 RPC(원본 api/modules/blocks.ts getLinkMetadata·saveBookmarkPreview·resolveEmbedLink)와 HTML 메타 읽기.
# 외부 주소는 Task 6의 safe_fetch로만 가져온다. 테스트는 127.0.0.1 응답기와 개발용 루프백 허용 설정만 쓴다.
import json
import time

import pytest

from app.config import get_settings
from app.links.handlers import PREVIEW_PER_MINUTE, reset_budget
from app.links.meta import decode_body, iframe_src, is_http_url, parse_meta, video_embed
from app.records.store import get_record, new_id
from tests.db_fixtures import add_permissions, as_user, call, dbws, text  # noqa: F401  (dbws는 픽스처)
from tests.file_fixtures import upload_dir  # noqa: F401  (upload_dir는 픽스처)
from tests.link_fixtures import responder  # noqa: F401  (responder는 픽스처)
from tests.members_fixtures import mws  # noqa: F401
from tests.test_apply_changes import apply, op, tx

U1, U2, U3 = "hong@example.com", "kim@example.com", "lee@example.com"
YOUTUBE = "https://www.youtube.com/watch?v=abc"


@pytest.fixture(autouse=True)
def dev_fetch(monkeypatch):
    """개발 설정 + 루프백 허용(테스트 응답기를 가져올 수 있게), 미리보기 켬, 호출 횟수 기록은 테스트마다 비움."""
    settings = get_settings()
    monkeypatch.setattr(settings, "app_env", "development")
    monkeypatch.setattr(settings, "link_fetch_allow_loopback", True)
    monkeypatch.setattr(settings, "link_preview_enabled", True)
    reset_budget()
    yield
    reset_budget()


def report_page(cover: str = "", icon: str = '<link rel="icon" href="/static/fav.png">') -> str:
    return (
        "<html><head><title>예전 제목</title>"
        '<meta property="og:title" content="분기 보고서">'
        '<meta name="description" content="  3분기   실적 &amp; 계획  ">'
        f'{cover}{icon}</head><body>본문</body></html>'
    )


def test_parse_meta():
    base = "https://example.com/docs/a.html"
    html = (
        "<html><head><TITLE> 그냥   제목 </TITLE>"
        '<meta content="오픈 &amp; 그래프 &#xAC00;" property="og:title">'
        "<meta name='twitter:description' content='트윗 설명'>"
        '<meta property="og:image" content="img/cover.png">'
        '<link rel="apple-touch-icon" href="/apple.png">'
        '<link rel="shortcut icon" href="../favicon-32.png">'
        '<link rel="alternate" type="application/json+oembed" href="/oembed?url=a&amp;format=json">'
        "</head></html>"
    )
    m = parse_meta(html, base)
    assert m.title == "오픈 & 그래프 가"  # og:title이 <title>보다 먼저, 엔터티 풀림
    assert m.description == "트윗 설명"
    assert m.image == "https://example.com/docs/img/cover.png"  # 상대 주소 → 절대 주소
    assert m.icon == "https://example.com/favicon-32.png"
    assert m.oembed == "https://example.com/oembed?url=a&format=json"
    # og가 없으면 <title>, 아이콘 링크가 없으면 /favicon.ico, 공백 정리
    m = parse_meta("<title>\n  간단한\t\t제목 </title>", "https://example.com/x/y")
    assert m.title == "간단한 제목"
    assert m.icon == "https://example.com/favicon.ico"
    assert m.description is None and m.image is None and m.oembed is None
    # 길이 상한: 제목 500자, 설명 1,000자
    m = parse_meta(f'<meta property="og:title" content="{"가" * 900}"><meta name="description" content="{"나" * 2000}">',
                   "https://example.com/")
    assert len(m.title) == 500 and len(m.description) == 1000
    # 앞 300,000자만 본다
    m = parse_meta(" " * 300_000 + "<title>늦은 제목</title>", "https://example.com/")
    assert m.title is None
    # http(s)가 아닌 이미지·아이콘 주소는 버린다
    m = parse_meta('<meta property="og:image" content="javascript:alert(1)"><link rel="icon" href="data:image/png;base64,AA">',
                   "https://example.com/")
    assert m.image is None and m.icon == "https://example.com/favicon.ico"
    # EUC-KR 본문(<meta charset="euc-kr">)의 한글 제목
    body = '<html><head><meta charset="euc-kr"><title>한글 제목</title></head></html>'.encode("cp949")
    assert parse_meta(decode_body(body, "text/html"), "https://example.com/").title == "한글 제목"
    # 헤더의 문자셋이 우선
    assert decode_body("제목".encode("cp949"), "text/html; charset=EUC-KR") == "제목"
    # 모르는 문자셋이면 UTF-8(깨진 바이트는 바꿈)
    assert decode_body(b"ok\xff", "text/html; charset=nope") == "ok�"


N = 300_000
MALICIOUS = {
    "title_open": "<title>" * (N // 7),
    "title_lt": "<title>" + "<" * (N - 20) + "</title>",
    "title_unclosed": "<title>" + "a" * N,
    "meta_noclose": "<meta" * (N // 5),
    "meta_quote": '<meta a="' * (N // 9),
    "meta_unclosed_quote": '<meta property="og:title" content="' + "x" * N,
    "meta_eq": "<meta content=" + 'a="' * (N // 3) + ">",
    "meta_spaces": "<meta a" + " " * N + "b",
    "link_noclose": "<link" * (N // 5),
    "link_quote": "<link rel='icon' href='" * (N // 23),
    "iframe_noclose": "<iframe" * (N // 7),
    "iframe_src_quote": '<iframe src="' * (N // 13),
    "lt_only": "<" * N,
}


@pytest.mark.parametrize("name", list(MALICIOUS))
def test_malicious_html_is_fast(name):
    # 가져온 HTML은 공격자가 정한다. 정규식이 되풀이해 훑으면(ReDoS) 워커 하나뿐인 서버 전체가 멈추므로 선형이어야 한다
    s = MALICIOUS[name]
    started = time.perf_counter()
    parse_meta(s, "https://example.com/")
    decode_body(s.encode(), "text/html")
    iframe_src(s)
    assert time.perf_counter() - started < 0.5, name


def test_video_embed():
    assert video_embed("https://youtu.be/abc") == "https://www.youtube.com/embed/abc"
    assert video_embed("https://www.youtube.com/watch?v=abc&t=10") == "https://www.youtube.com/embed/abc"
    assert video_embed("https://m.youtube.com/watch?v=abc") == "https://www.youtube.com/embed/abc"
    assert video_embed("https://youtube.com/shorts/xyz_1-2") == "https://www.youtube.com/embed/xyz_1-2"
    assert video_embed("https://vimeo.com/123456") == "https://player.vimeo.com/video/123456"
    assert video_embed("https://www.loom.com/share/abc123def") == "https://www.loom.com/embed/abc123def"
    for url in ("https://example.com/watch?v=abc", "https://vimeo.com/about", "https://www.youtube.com/",
                "https://www.youtube.com/watch?v=a%22b", "not a url", "javascript:alert(1)"):
        assert video_embed(url) is None, url
    assert is_http_url("https://example.com/") and not is_http_url("javascript:alert(1)") and not is_http_url(None)
    assert iframe_src('<iframe width="1" src="https://player.example/1?a=1&amp;b=2"></iframe>') == "https://player.example/1?a=1&b=2"
    assert iframe_src('<iframe src="javascript:alert(1)">') is None
    assert iframe_src("<div>없음</div>") is None and iframe_src(None) is None


async def test_get_link_metadata(client, db, mws, responder):
    responder.html("/report", report_page())
    res = await call(client, "getLinkMetadata", {"url": responder.url("/report")})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body == {
        "url": responder.url("/report"),
        "title": "분기 보고서",
        "description": "3분기 실적 & 계획",
        "icon_url": responder.url("/static/fav.png"),
        "provider": "127.0.0.1",
    }
    # 사설 주소는 가져오지 않고 제목 없이 돌려준다
    res = await call(client, "getLinkMetadata", {"url": "http://10.0.0.1/"})
    assert res.status_code == 200, res.text
    assert res.json()["title"] is None and res.json()["provider"] == "10.0.0.1"
    # 앞의 www.는 뺀다(내부 이름이라 이름을 풀지 않고 막혀도 200)
    res = await call(client, "getLinkMetadata", {"url": "https://www.localhost/"})
    assert res.status_code == 200 and res.json() == {
        "url": "https://www.localhost/", "title": None, "description": None, "icon_url": None, "provider": "localhost",
    }
    # HTML이 아니면 제목이 없다
    responder.routes["/data.json"] = (200, {"Content-Type": "application/json"}, b'{"title": "x"}')
    res = await call(client, "getLinkMetadata", {"url": responder.url("/data.json")})
    assert res.status_code == 200 and res.json()["title"] is None
    for bad in ("ftp://x", "javascript:alert(1)", "", None, 5):
        res = await call(client, "getLinkMetadata", {"url": bad})
        assert res.status_code == 400, bad
        assert res.json()["message"] == "올바른 주소가 아닙니다."
    # 비로그인
    await call(client, "signOut")
    client.cookies.clear()
    res = await call(client, "getLinkMetadata", {"url": responder.url("/report")})
    assert res.status_code == 401


async def _bookmark(client, space_id: str, page_id: str, url: str) -> str:
    bid = new_id()
    res = await apply(client, tx(
        op("block", bid, [], "set", {
            "id": bid, "type": "bookmark", "properties": {"link": [[url]]}, "parent_id": page_id,
            "parent_table": "block", "alive": True, "space_id": space_id,
        }, space_id=space_id),
        op("block", page_id, ["content"], "listAfter", {"id": bid}, space_id=space_id),
    ))
    assert res.status_code == 200, res.text
    return bid


async def test_save_bookmark_preview(client, db, dbws, responder):
    cover = f'<meta property="og:image" content="{responder.url("/cover.png")}">'
    responder.html("/report", report_page(cover=cover, icon='<link rel="icon" href="javascript:alert(1)">'))
    url = responder.url("/report")
    s, page = dbws["space"], dbws["private"]
    bid = await _bookmark(client, s, page, url)
    before = (await get_record(db, "block", bid)).get("last_edited_time") or 0

    body = {"type": "external-bookmark", "block": {"id": bid, "spaceId": s}, "url": url}
    res = await call(client, "saveBookmarkPreview", body)
    assert res.status_code == 200, res.text
    out = res.json()
    assert out["url"] == url
    assert out["metadata"]["title"] == "분기 보고서"
    assert out["metadata"]["image"] == responder.url("/cover.png")
    assert "oembed" not in out["metadata"]  # 값 없는 키는 뺀다
    assert out["recordMap"]["block"][bid]["value"]["value"]["properties"]["title"] == [["분기 보고서"]]
    saved = await get_record(db, "block", bid)
    assert saved["properties"]["title"] == [["분기 보고서"]]
    assert saved["properties"]["description"] == [["3분기 실적 & 계획"]]
    assert saved["properties"]["link"] == [[url]]
    assert saved["format"]["bookmark_cover"] == responder.url("/cover.png")
    # javascript: 아이콘은 저장되지 않는다(아이콘 링크가 쓸 수 없으면 /favicon.ico)
    assert saved["format"]["bookmark_icon"] == responder.url("/favicon.ico")
    assert saved["last_edited_time"] > before

    # 메타를 가져오지 못해도 last_edited_time은 쓴다
    first = saved["last_edited_time"]
    res = await call(client, "saveBookmarkPreview", {**body, "url": "http://10.0.0.1/"})
    assert res.status_code == 200, res.text
    assert res.json()["metadata"] == {}
    again = await get_record(db, "block", bid)
    assert again["last_edited_time"] >= first
    assert again["properties"]["title"] == [["분기 보고서"]]

    # 없는 블록 → 404, 주소가 아니면 400
    res = await call(client, "saveBookmarkPreview", {**body, "block": {"id": new_id(), "spaceId": s}})
    assert res.status_code == 404 and res.json()["message"] == "블록을 찾을 수 없습니다."
    res = await call(client, "saveBookmarkPreview", {**body, "url": "javascript:alert(1)"})
    assert res.status_code == 400
    # 북마크가 아닌 블록(페이지)에는 저장하지 않는다
    n = len(responder.requests)
    res = await call(client, "saveBookmarkPreview", {**body, "block": {"id": page, "spaceId": s}})
    assert res.status_code == 400 and res.json()["message"] == "북마크 블록에만 미리보기를 저장할 수 있습니다."
    assert len(responder.requests) == n

    # 읽기만 가능한 u2 → 403, 공유받지 않은 u3 → 403
    await add_permissions(db, page, {"type": "user_permission", "user_id": dbws["u2"], "role": "reader"})
    n = len(responder.requests)
    await as_user(client, U2)
    res = await call(client, "saveBookmarkPreview", body)
    assert res.status_code == 403 and res.json()["message"] == "이 페이지를 편집할 권한이 없습니다."
    await as_user(client, U3)
    res = await call(client, "saveBookmarkPreview", body)
    assert res.status_code == 403
    assert len(responder.requests) == n  # 권한이 없으면 가져오지도 않는다

    # 지운 블록 → 404
    await as_user(client, U1)
    res = await apply(client, tx(op("block", bid, [], "update", {"alive": False}, space_id=s)))
    assert res.status_code == 200, res.text
    res = await call(client, "saveBookmarkPreview", body)
    assert res.status_code == 404


async def test_resolve_embed_link(client, db, mws, responder):
    res = await call(client, "resolveEmbedLink", {"source": YOUTUBE, "pageWidth": 2000, "type": "embed"})
    assert res.status_code == 200, res.text
    assert res.json() == {
        "type": "video", "empty": False,
        "format": {"display_source": "https://www.youtube.com/embed/abc", "block_width": 708, "block_height": 398,
                   "block_preserve_scale": True},
        "properties": {"source": [[YOUTUBE]]},
    }
    res = await call(client, "resolveEmbedLink", {"source": YOUTUBE, "pageWidth": 400, "type": "embed"})
    assert res.json()["format"]["block_width"] == 400 and res.json()["format"]["block_height"] == 225
    res = await call(client, "resolveEmbedLink", {"source": YOUTUBE, "type": "embed"})
    assert res.json()["format"]["block_width"] == 708

    # 일반 주소: HTML의 oEmbed 링크를 따라가 iframe src를 쓴다(높이는 120~1200)
    oembed = responder.url("/oembed.json")
    responder.html("/page", f'<link rel="alternate" type="application/json+oembed" href="{oembed}">')
    responder.routes["/oembed.json"] = (200, {"Content-Type": "application/json"}, json.dumps(
        {"type": "rich", "html": '<iframe src="https://player.example/1" width="600"></iframe>', "height": 5000}
    ).encode())
    page = responder.url("/page")
    res = await call(client, "resolveEmbedLink", {"source": page, "pageWidth": 600, "type": "embed"})
    assert res.status_code == 200, res.text
    out = res.json()
    assert out["type"] == "embed" and out["empty"] is False
    assert out["format"]["display_source"] == "https://player.example/1"
    assert out["format"]["block_height"] == 1200
    assert out["properties"] == {"source": [[page]]}
    responder.routes["/oembed.json"] = (200, {"Content-Type": "application/json"}, json.dumps(
        {"type": "video", "html": '<iframe src="https://player.example/2">', "height": 10}).encode())
    res = await call(client, "resolveEmbedLink", {"source": page, "pageWidth": 600, "type": "embed"})
    assert res.json()["format"]["block_height"] == 120

    # 사진 oEmbed → 이미지
    responder.routes["/oembed.json"] = (200, {"Content-Type": "application/json"}, json.dumps(
        {"type": "photo", "url": "https://img.example/p.jpg", "width": 300, "height": 200}).encode())
    res = await call(client, "resolveEmbedLink", {"source": page, "pageWidth": 600, "type": "embed"})
    out = res.json()
    assert out["type"] == "image" and out["empty"] is False
    assert out["format"]["display_source"] == "https://img.example/p.jpg"

    empty = {"type": "embed", "empty": True, "format": {}, "properties": {}}
    # iframe src가 javascript:면 빈 embed
    responder.routes["/oembed.json"] = (200, {"Content-Type": "application/json"}, json.dumps(
        {"html": '<iframe src="javascript:alert(1)">', "height": 300}).encode())
    res = await call(client, "resolveEmbedLink", {"source": page, "pageWidth": 600, "type": "embed"})
    assert res.json() == empty
    # oEmbed html은 앞 16KB만 본다(그 뒤의 iframe은 무시)
    responder.routes["/oembed.json"] = (200, {"Content-Type": "application/json"}, json.dumps(
        {"html": " " * (16 * 1024) + '<iframe src="https://player.example/late">', "height": 300}).encode())
    res = await call(client, "resolveEmbedLink", {"source": page, "pageWidth": 600, "type": "embed"})
    assert res.json() == empty
    # oEmbed가 JSON이 아니면 빈 embed
    responder.routes["/oembed.json"] = (200, {"Content-Type": "application/json"}, b"not json")
    res = await call(client, "resolveEmbedLink", {"source": page, "pageWidth": 600, "type": "embed"})
    assert res.json() == empty
    # oEmbed 링크가 사설 주소를 가리키면 가져오지 않고 빈 embed
    responder.html("/evil", '<link type="application/json+oembed" href="http://169.254.169.254/oembed">')
    res = await call(client, "resolveEmbedLink", {"source": responder.url("/evil"), "pageWidth": 600, "type": "embed"})
    assert res.json() == empty
    # 주소가 아니거나 가져오지 못하면 빈 embed
    for source in ("그냥 글", "javascript:alert(1)", None, "http://10.0.0.1/"):
        res = await call(client, "resolveEmbedLink", {"source": source, "pageWidth": 600, "type": "embed"})
        assert res.status_code == 200 and res.json() == empty, source
    # 비로그인 → 401
    await call(client, "signOut")
    client.cookies.clear()
    res = await call(client, "resolveEmbedLink", {"source": YOUTUBE, "pageWidth": 600, "type": "embed"})
    assert res.status_code == 401
    res = await call(client, "saveBookmarkPreview", {"block": {"id": new_id()}, "url": YOUTUBE})
    assert res.status_code == 401


async def test_preview_disabled(monkeypatch, client, db, dbws, responder):
    monkeypatch.setattr(get_settings(), "link_preview_enabled", False)
    responder.html("/report", report_page())
    url = responder.url("/report")
    res = await call(client, "getLinkMetadata", {"url": url})
    assert res.status_code == 200, res.text
    assert res.json()["title"] is None and res.json()["provider"] == "127.0.0.1"
    # 북마크는 주소만(제목 없음), last_edited_time은 쓴다
    bid = await _bookmark(client, dbws["space"], dbws["private"], url)
    res = await call(client, "saveBookmarkPreview", {"block": {"id": bid, "spaceId": dbws["space"]}, "url": url})
    assert res.status_code == 200, res.text
    assert "title" not in ((await get_record(db, "block", bid)).get("properties") or {})
    # 일반 주소 임베드는 빈 embed, YouTube 변환은 여전히 된다
    res = await call(client, "resolveEmbedLink", {"source": url, "pageWidth": 600, "type": "embed"})
    assert res.json()["empty"] is True
    res = await call(client, "resolveEmbedLink", {"source": YOUTUBE, "pageWidth": 600, "type": "embed"})
    assert res.json()["type"] == "video"
    assert responder.requests == []  # 응답기에 요청이 하나도 가지 않았다


async def test_preview_budget(client, db, mws):
    # 사설 주소는 가져오지 않고 바로 끝나지만 횟수에는 든다
    for _ in range(PREVIEW_PER_MINUTE):
        res = await call(client, "getLinkMetadata", {"url": "http://10.0.0.1/"})
        assert res.status_code == 200, res.text
    res = await call(client, "getLinkMetadata", {"url": "http://10.0.0.1/"})
    assert res.status_code == 429
    assert res.json()["message"] == "링크 미리보기를 너무 자주 요청했습니다. 1분 뒤 다시 시도하세요."
    # 가져오기가 없는 YouTube 변환은 상한과 무관
    res = await call(client, "resolveEmbedLink", {"source": YOUTUBE, "pageWidth": 600, "type": "embed"})
    assert res.status_code == 200 and res.json()["type"] == "video"
    # 다른 사람은 따로 센다
    await as_user(client, U2)
    res = await call(client, "getLinkMetadata", {"url": "http://10.0.0.1/"})
    assert res.status_code == 200


async def test_bookmark_preview_drops_file_urls(client, db, dbws, responder, upload_dir):
    # 외부 페이지 메타에 이 서버의 /files/<id> 주소가 있으면(남의 파일일 수 있음) 그 값은 저장하지 않는다
    # (넣으면 새 참조 검사가 403으로 미리보기 전체를 막는다)
    from sqlalchemy import select

    from app.files.refs import file_refs
    from tests.file_fixtures import upload

    await as_user(client, U2)
    res = await upload(client)
    assert res.status_code == 200, res.text
    fid, furl = res.json()["id"], res.json()["url"]
    await as_user(client, U1)
    page_html = (
        f'<html><head><title>보고서 {furl}</title>'
        f'<meta name="description" content="3분기 실적">'
        f'<meta property="og:image" content="{responder.url(furl)}">'
        f'<link rel="icon" href="{responder.url("/files/" + fid)}"></head><body></body></html>'
    )
    responder.html("/leak", page_html)
    url = responder.url("/leak")
    s, page = dbws["space"], dbws["private"]
    bid = await _bookmark(client, s, page, url)
    res = await call(client, "saveBookmarkPreview", {"type": "external-bookmark", "block": {"id": bid, "spaceId": s},
                                                     "url": url})
    assert res.status_code == 200, res.text
    assert res.json()["metadata"] == {"description": "3분기 실적"}
    saved = await get_record(db, "block", bid)
    assert saved["properties"]["description"] == [["3분기 실적"]]
    assert "title" not in saved["properties"]
    assert "bookmark_cover" not in (saved.get("format") or {}) and "bookmark_icon" not in (saved.get("format") or {})
    refs = (await db.execute(select(file_refs.c.tbl).where(file_refs.c.file_id == fid))).all()
    assert refs == []
