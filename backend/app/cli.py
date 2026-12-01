import argparse
import asyncio
import getpass
import sys

from app.auth.users import create_user
from app.config import get_settings
from app.db import SessionLocal, engine
from app.dev.join_workspace import join_workspace
from app.dev.sample_users import seed_sample_users
from app.files.gc import collect_garbage
from app.files.gc import report_text as gc_report_text
from app.files.refs import reindex_all as reindex_file_refs
from app.files.store import upload_root
from app.records.permissions import WORKSPACE_ROLES
from app.search.index import reindex_all


async def _create_user(email: str, name: str, admin: bool, password: str) -> None:
    async with SessionLocal() as db:
        user = await create_user(db, email, name, password, is_admin=admin)
    print(f"created user {user.email}")


async def _seed(password: str, app_env: str) -> None:
    async with SessionLocal() as db:
        count = await seed_sample_users(db, password, app_env)
    print(f"created {count} sample users")


async def _join(email: str, space_id: str, role: str, app_env: str) -> None:
    async with SessionLocal() as db:
        await join_workspace(db, email, space_id, role, app_env)
    print(f"{email} 을(를) 워크스페이스 {space_id} 에 {role} 로 추가했습니다.")


async def _reindex() -> None:
    async with SessionLocal() as db:
        n = await reindex_all(db)
    print(f"검색 색인을 다시 만들었습니다: 블록 {n}개")


async def _files_reindex() -> None:
    async with SessionLocal() as db:
        n = await reindex_file_refs(db)
    print(f"파일 참조를 다시 채웠습니다: 레코드 {n}개")


async def _files_gc(older_than_days: int, apply: bool) -> None:
    async with SessionLocal() as db:
        report = await collect_garbage(db, upload_root(), older_than_days=older_than_days, dry_run=not apply)
    print(gc_report_text(report, dry_run=not apply))


async def _run(coro) -> None:
    try:
        await coro
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    cu = sub.add_parser("create-user", help="사용자를 만든다")
    cu.add_argument("--email", required=True)
    cu.add_argument("--name", required=True)
    cu.add_argument("--admin", action="store_true")
    sub.add_parser("seed-sample-users", help="개발용 샘플 계정을 만든다")
    jw = sub.add_parser("join-workspace", help="개발용: 기존 사용자를 워크스페이스에 넣는다")
    jw.add_argument("email")
    jw.add_argument("space_id")
    jw.add_argument("--role", default="editor", choices=list(WORKSPACE_ROLES))
    sub.add_parser("reindex-search", help="모든 블록의 검색 색인을 다시 만든다")
    sub.add_parser("files-reindex", help="레코드에 든 파일 주소로 파일 참조(file_refs)를 다시 채운다")
    gc = sub.add_parser("files-gc", help="쓰지 않는 업로드 파일을 정리한다(기본은 세기만, --apply일 때만 지운다)")
    gc.add_argument("--older-than-days", type=int, default=7, help="참조 없는 파일을 이 일수보다 오래됐을 때만 지운다")
    mode = gc.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="세기만 한다(기본)")
    mode.add_argument("--apply", action="store_true", help="실제로 지운다")
    args = parser.parse_args(argv)
    settings = get_settings()

    try:
        if args.command == "create-user":
            password = getpass.getpass("비밀번호: ")
            if password != getpass.getpass("비밀번호 확인: "):
                print("비밀번호가 서로 다릅니다.", file=sys.stderr)
                return 1
            if not password:
                print("비밀번호를 입력하세요.", file=sys.stderr)
                return 1
            coro = _create_user(args.email, args.name, args.admin, password)
        elif args.command == "reindex-search":
            coro = _reindex()
        elif args.command == "files-reindex":
            coro = _files_reindex()
        elif args.command == "files-gc":
            # 실제로 지울 때는 방금 올려 아직 넣기 전인 파일을 지우지 않도록 하루 이상만 받는다
            minimum = 1 if args.apply else 0
            if args.older_than_days < minimum:
                print(f"--older-than-days는 {minimum} 이상이어야 합니다.", file=sys.stderr)
                return 1
            coro = _files_gc(args.older_than_days, args.apply)
        elif args.command == "join-workspace":
            coro = _join(args.email, args.space_id, args.role, settings.app_env)
        else:
            if not settings.sample_user_password:
                print("SAMPLE_USER_PASSWORD 설정이 필요합니다.", file=sys.stderr)
                return 1
            coro = _seed(settings.sample_user_password, settings.app_env)

        # psycopg 비동기는 Windows에서 SelectorEventLoop가 필요하다.
        with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
            runner.run(_run(coro))
    except (ValueError, RuntimeError) as err:
        print(str(err), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
