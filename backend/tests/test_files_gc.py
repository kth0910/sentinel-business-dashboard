# 쓰지 않는 업로드 파일 정리(files-gc): 영구 삭제된 레코드의 참조, 오래된 고아 파일, 디스크와 DB가 어긋난 것.
import os

from sqlalchemy import delete, select, update

from app.cli import main as cli_main
from app.files.gc import GcReport, collect_garbage
from app.files.refs import file_refs
from app.files.rules import path_of
from app.files.store import files, store_bytes
from app.records.serverwrite import ServerWrite
from app.records.store import new_id, now_ms, records
from tests.file_fixtures import PNG_1PX, upload_dir  # noqa: F401  (upload_dir는 픽스처)

DAY = 86_400_000
NOW = now_ms()
USER = "user-gc"


async def stored(db, *, age_days: float = 8, private: bool = False) -> str:
    """파일 하나를 저장하고 만든 시각을 `age_days`일 전으로 옮긴다 → 파일 ID."""
    f = await store_bytes(db, "a.png", PNG_1PX, USER, None, "image/png", private=private)
    await db.execute(update(files).where(files.c.id == f.id).values(created_time=NOW - int(age_days * DAY)))
    await db.commit()
    return f.id


async def file_ids(db) -> set[str]:
    return set((await db.execute(select(files.c.id))).scalars())


async def ref_count(db, file_id: str) -> int:
    return len((await db.execute(select(file_refs.c.tbl).where(file_refs.c.file_id == file_id))).all())


async def save_block(db, bid: str, url: str | None) -> None:
    """서버 쓰기로 이미지 블록을 저장한다(주소가 있으면 참조가 쌓인다)."""
    async with ServerWrite(db) as w:
        await w.save("block", {
            "id": bid, "type": "image", "alive": True, "space_id": "s1", "parent_id": "p1", "parent_table": "block",
            "properties": {"source": [[url]]} if url else {},
        })


async def test_gc_dry_run_changes_nothing(db, upload_dir):
    fid = await stored(db)
    report = await collect_garbage(db, upload_dir, now_ms=NOW)
    assert isinstance(report, GcReport)
    assert report.orphan_files == 1 and report.orphan_bytes == len(PNG_1PX)
    assert report.stale_refs == 0 and report.missing_on_disk == 0
    assert report.stray_disk_files == 0 and report.stale_parts == 0
    assert await file_ids(db) == {fid}
    assert path_of(upload_dir, fid).is_file()


async def test_gc_removes_old_orphans_only(db, upload_dir):
    old = await stored(db, age_days=8)
    fresh = await stored(db, age_days=1)
    used = await stored(db, age_days=8)
    private = await stored(db, age_days=8, private=True)
    await save_block(db, new_id(), f"/files/{used}/a.png")
    assert await ref_count(db, used) == 1

    report = await collect_garbage(db, upload_dir, dry_run=False, now_ms=NOW)
    assert report.orphan_files == 1 and report.orphan_bytes == len(PNG_1PX)
    assert await file_ids(db) == {fresh, used, private}
    assert not path_of(upload_dir, old).exists()
    for fid in (fresh, used, private):
        assert path_of(upload_dir, fid).is_file()
    # 기간을 줄이면 1일 된 고아도 지운다
    report = await collect_garbage(db, upload_dir, older_than_days=0, dry_run=False, now_ms=NOW)
    assert report.orphan_files == 1
    assert await file_ids(db) == {used, private}
    # 다시 돌려도 지울 것이 없다
    report = await collect_garbage(db, upload_dir, dry_run=False, now_ms=NOW)
    assert report == GcReport(0, 0, 0, 0, 0, 0)


async def test_gc_keeps_removed_but_referenced(db, upload_dir):
    fid = await stored(db, age_days=30)
    bid = new_id()
    await save_block(db, bid, f"/files/{fid}/a.png")
    await save_block(db, bid, None)  # 값에서 주소를 지움(참조 줄은 남음)
    assert await ref_count(db, fid) == 1
    report = await collect_garbage(db, upload_dir, dry_run=False, now_ms=NOW)
    assert report.orphan_files == 0 and report.stale_refs == 0
    assert await file_ids(db) == {fid}

    # 영구 삭제 흉내: 레코드를 직접 지운다
    await db.execute(delete(records).where(records.c.tbl == "block", records.c.id == bid))
    await db.commit()
    # 미리 보기는 세기만 한다(지울 참조뿐인 파일도 실제 실행처럼 고아로 센다)
    report = await collect_garbage(db, upload_dir, now_ms=NOW)
    assert report.stale_refs == 1 and report.orphan_files == 1
    assert await ref_count(db, fid) == 1 and await file_ids(db) == {fid}
    report = await collect_garbage(db, upload_dir, dry_run=False, now_ms=NOW)
    assert report.stale_refs == 1
    assert await ref_count(db, fid) == 0
    # 참조를 지운 실행에서 바로 고아가 된다(순서: 참조 → 파일)
    assert report.orphan_files == 1
    assert await file_ids(db) == set()
    assert not path_of(upload_dir, fid).exists()


async def test_gc_disk_drift(db, upload_dir):
    kept = await stored(db, age_days=1)
    lost = await stored(db, age_days=1)
    path_of(upload_dir, lost).unlink()
    stray = new_id()
    path_of(upload_dir, stray).parent.mkdir(parents=True, exist_ok=True)
    path_of(upload_dir, stray).write_bytes(b"left over")
    tmp = upload_dir / "tmp"
    old_part, new_part = tmp / f"{new_id()}.part", tmp / f"{new_id()}.part"
    old_part.write_bytes(b"x")
    new_part.write_bytes(b"y")
    os.utime(old_part, ((NOW - 2 * DAY) / 1000, (NOW - 2 * DAY) / 1000))
    os.utime(new_part, ((NOW - DAY // 2) / 1000, (NOW - DAY // 2) / 1000))
    # 이름이 파일 ID가 아닌 디스크 파일은 건드리지 않는다
    other = upload_dir / "ab" / "notes.txt"
    other.parent.mkdir(parents=True, exist_ok=True)
    other.write_text("x")

    report = await collect_garbage(db, upload_dir, now_ms=NOW)
    assert (report.missing_on_disk, report.stray_disk_files, report.stale_parts) == (1, 1, 1)
    assert path_of(upload_dir, stray).exists() and old_part.exists()

    report = await collect_garbage(db, upload_dir, dry_run=False, now_ms=NOW)
    assert (report.missing_on_disk, report.stray_disk_files, report.stale_parts) == (1, 1, 1)
    assert not path_of(upload_dir, stray).exists()
    assert not old_part.exists() and new_part.exists()
    assert other.exists()
    assert await file_ids(db) == {kept, lost}  # 디스크에 없는 줄은 그대로
    assert path_of(upload_dir, kept).is_file()


async def test_gc_stale_refs_batched(db, upload_dir, monkeypatch):
    import app.files.gc as gc

    monkeypatch.setattr(gc, "BATCH", 2)
    fid = await stored(db, age_days=1)
    keep = new_id()
    await save_block(db, keep, f"/files/{fid}/a.png")
    gone = [new_id() for _ in range(5)]
    for bid in gone:
        await save_block(db, bid, f"/files/{fid}/a.png")
    await db.execute(delete(records).where(records.c.tbl == "block", records.c.id.in_(gone)))
    await db.commit()
    assert await ref_count(db, fid) == 6
    report = await collect_garbage(db, upload_dir, now_ms=NOW)
    assert report.stale_refs == 5 and await ref_count(db, fid) == 6
    report = await collect_garbage(db, upload_dir, dry_run=False, now_ms=NOW)
    assert report.stale_refs == 5 and report.orphan_files == 0
    rows = (await db.execute(select(file_refs.c.record_id).where(file_refs.c.file_id == fid))).scalars().all()
    assert rows == [keep]


async def test_gc_empty_root(db, tmp_path):
    report = await collect_garbage(db, tmp_path / "nothing", dry_run=False, now_ms=NOW)
    assert report == GcReport(0, 0, 0, 0, 0, 0)


def test_cli_files_gc_args(monkeypatch, capsys):
    import app.cli as cli

    seen = {}

    async def fake(older_than_days: int, apply: bool) -> None:
        seen.update(days=older_than_days, apply=apply)

    async def run(coro) -> None:  # 앱 엔진을 닫지 않는다
        await coro

    monkeypatch.setattr(cli, "_files_gc", fake)
    monkeypatch.setattr(cli, "_run", run)
    assert cli_main(["files-gc"]) == 0
    assert seen == {"days": 7, "apply": False}
    assert cli_main(["files-gc", "--dry-run", "--older-than-days", "3"]) == 0
    assert seen == {"days": 3, "apply": False}
    assert cli_main(["files-gc", "--apply"]) == 0
    assert seen == {"days": 7, "apply": True}
    # 실제로 지울 때는 최소 1일(미리 보기는 0도 됨)
    seen.clear()
    assert cli_main(["files-gc", "--apply", "--older-than-days", "0"]) == 1
    assert seen == {}
    assert "1 이상" in capsys.readouterr().err
    assert cli_main(["files-gc", "--older-than-days", "0"]) == 0
    assert seen == {"days": 0, "apply": False}
    assert cli_main(["files-gc", "--older-than-days", "-1"]) == 1


def test_gc_report_text():
    from app.files.gc import report_text

    text = report_text(GcReport(2, 2048, 3, 1, 4, 5), dry_run=True)
    assert "참조 없는 파일 2개" in text and "--apply" in text
    assert "--apply" not in report_text(GcReport(0, 0, 0, 0, 0, 0), dry_run=False)


async def test_gc_drops_notification_refs(db, upload_dir):
    # 참조를 만들지 않는 표(알림)의 옛 참조 줄은 영구 삭제된 레코드의 참조처럼 지우고, 그 줄뿐인 파일은 고아다
    fid = await stored(db, age_days=30)
    nid = new_id()
    async with ServerWrite(db) as w:
        await w.save("notification", {"id": nid, "user_id": USER, "space_id": "s1", "type": "comment",
                                      "activity": {"text": f"/files/{fid}/a.png"}})
    assert await ref_count(db, fid) == 0  # 새로 쌓이지 않는다
    await db.execute(file_refs.insert().values(file_id=fid, tbl="notification", record_id=nid, prop_id="",
                                               space_id="s1", created_time=NOW))  # 고치기 전에 쌓인 줄
    await db.commit()
    report = await collect_garbage(db, upload_dir, now_ms=NOW)
    assert report.stale_refs == 1 and report.orphan_files == 1
    report = await collect_garbage(db, upload_dir, dry_run=False, now_ms=NOW)
    assert report.stale_refs == 1 and report.orphan_files == 1
    assert await ref_count(db, fid) == 0 and await file_ids(db) == set()
