"""The `crm` command line entry point. Later issues add subcommands here."""

import argparse
import asyncio
import getpass
import sys
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Any

from crm.core.config import ConfigError, get_settings


def _serve(args: argparse.Namespace) -> int:
    import uvicorn

    get_settings()  # fail fast with a clean message before uvicorn starts
    uvicorn.run(
        "crm.main:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        reload=args.reload,
        # psycopg's async mode cannot use Windows' default ProactorEventLoop.
        loop="asyncio:SelectorEventLoop" if sys.platform == "win32" else "auto",
        # Logging is configured by create_app(); uvicorn's access log would include
        # query strings (OAuth code/state), so the request middleware logs instead.
        log_config=None,
        access_log=False,
        # Trust X-Forwarded-For only from the local nginx (login throttling by IP).
        proxy_headers=True,
        forwarded_allow_ips="127.0.0.1",
    )
    return 0


def _run_async(coro_fn: Callable[[], Awaitable[int]]) -> int:
    # psycopg's async mode cannot use Windows' default ProactorEventLoop.
    factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    with asyncio.Runner(loop_factory=factory) as runner:
        return runner.run(coro_fn())


def _prompt_password(email: str) -> str | None:
    """Ask twice with getpass; never accepted as an argument (shell history, ps)."""
    from crm.auth import passwords

    first = getpass.getpass("Password: ")
    second = getpass.getpass("Repeat password: ")
    if first != second:
        print("Passwords do not match.", file=sys.stderr)
        return None
    try:
        passwords.check_policy(first, email)
    except passwords.PasswordPolicyError as error:
        messages = {
            "password_too_short": f"at least {passwords.MIN_LENGTH} characters",
            "password_too_long": f"at most {passwords.MAX_LENGTH} characters",
            "password_equals_email": "must not be the email address",
        }
        print(f"Password rejected: {messages.get(error.code, error.code)}.", file=sys.stderr)
        return None
    return first


async def _user_connection() -> Any:
    import psycopg
    from psycopg.rows import dict_row

    from crm.core.db import assert_safe_role

    conn = await psycopg.AsyncConnection.connect(
        get_settings().database_url.get_secret_value(), row_factory=dict_row
    )
    await assert_safe_role(conn)
    return conn


def _user_create(args: argparse.Namespace) -> int:
    from crm.auth import users
    from crm.auth.events import ACTOR_CLI

    get_settings()
    password = None if args.microsoft_only else _prompt_password(args.email)
    if password is None and not args.microsoft_only:
        return 1

    async def run() -> int:
        async with await _user_connection() as conn:
            try:
                user = await users.create_user(
                    conn,
                    email=args.email,
                    display_name=args.name,
                    password=password,
                    actor=ACTOR_CLI,
                )
            except users.UserExistsError:
                print("A user with that email already exists.", file=sys.stderr)
                return 1
            await conn.commit()
        print(f"Created user {user.id}.")
        return 0

    return _run_async(run)


def _user_set_password(args: argparse.Namespace) -> int:
    from crm.auth import users
    from crm.auth.events import ACTOR_CLI

    get_settings()
    password = _prompt_password(args.email)
    if password is None:
        return 1

    async def run() -> int:
        async with await _user_connection() as conn:
            try:
                user = await users.set_password(
                    conn, email=args.email, password=password, actor=ACTOR_CLI
                )
            except users.UserNotFoundError:
                print("No user with that email.", file=sys.stderr)
                return 1
            await conn.commit()
        print(f"Password changed for user {user.id}; all their sessions were signed out.")
        return 0

    return _run_async(run)


def _user_deactivate(args: argparse.Namespace) -> int:
    from crm.auth import users
    from crm.auth.events import ACTOR_CLI

    get_settings()

    async def run() -> int:
        async with await _user_connection() as conn:
            try:
                user = await users.deactivate_user(conn, email=args.email, actor=ACTOR_CLI)
            except users.UserNotFoundError:
                print("No user with that email.", file=sys.stderr)
                return 1
            await conn.commit()
        print(f"Deactivated user {user.id}; all their sessions were signed out.")
        return 0

    return _run_async(run)


def _migration_conninfo() -> str:
    url = get_settings().migration_database_url
    if url is None:
        raise ConfigError(
            "Invalid configuration:\n  - MIGRATION_DATABASE_URL: required by crm db-migrate "
            "and crm db-status (the schema-owner role)"
        )
    return url.get_secret_value()


def _db_migrate(args: argparse.Namespace) -> int:
    from crm.core import migrate

    conninfo = _migration_conninfo()
    directory: Path = args.dir or migrate.default_migrations_dir()
    try:
        if args.check:
            pending = migrate.check(conninfo, directory)
            if pending:
                print(f"{len(pending)} pending migration(s):")
                for file in pending:
                    print(f"  {file.filename}")
            else:
                print("no pending migrations; applied checksums match")
            return 0
        applied = migrate.migrate(conninfo, directory)
        if not applied:
            print("database is up to date")
    except migrate.MigrationError as error:
        print(f"crm db-migrate: {error}", file=sys.stderr)
        return 1
    return 0


def _db_status(args: argparse.Namespace) -> int:
    from crm.core import migrate

    conninfo = _migration_conninfo()
    directory: Path = args.dir or migrate.default_migrations_dir()
    try:
        applied, pending = migrate.status(conninfo, directory)
    except migrate.MigrationError as error:
        print(f"crm db-status: {error}", file=sys.stderr)
        return 1
    for done in applied:
        stamp = done.applied_at.isoformat(timespec="seconds")
        print(f"applied  {done.filename}  {stamp}  by {done.applied_by}")
    for file in pending:
        print(f"pending  {file.filename}")
    if not applied and not pending:
        print("no migrations")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="crm", description="Älgamo CRM")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="run the API server")
    serve.add_argument("--host", default="127.0.0.1")
    # 8020, not 8000: Attestro's local dev server uses 8000.
    serve.add_argument("--port", type=int, default=8020)
    serve.add_argument("--reload", action="store_true", help="reload on code changes (dev)")
    serve.set_defaults(func=_serve)

    dir_help = "migrations directory (default: migrations/ in the repository)"

    db_migrate = sub.add_parser(
        "db-migrate", help="apply pending SQL migrations (as MIGRATION_DATABASE_URL)"
    )
    db_migrate.add_argument(
        "--check",
        action="store_true",
        help="validate files and checksums and list pending migrations; apply nothing",
    )
    db_migrate.add_argument("--dir", type=Path, default=None, help=dir_help)
    db_migrate.set_defaults(func=_db_migrate)

    db_status = sub.add_parser("db-status", help="list applied and pending migrations")
    db_status.add_argument("--dir", type=Path, default=None, help=dir_help)
    db_status.set_defaults(func=_db_status)

    # Passwords are prompted for (twice), never passed as arguments.
    user_create = sub.add_parser(
        "user-create", help="create a user (e.g. the first admin); prompts for the password"
    )
    user_create.add_argument("--email", required=True)
    user_create.add_argument("--name", required=True, help="display name")
    user_create.add_argument(
        "--microsoft-only",
        action="store_true",
        help="no password; the user signs in with Microsoft only",
    )
    user_create.set_defaults(func=_user_create)

    user_set_password = sub.add_parser(
        "user-set-password", help="set a user's password (signs out all their sessions)"
    )
    user_set_password.add_argument("--email", required=True)
    user_set_password.set_defaults(func=_user_set_password)

    user_deactivate = sub.add_parser(
        "user-deactivate", help="deactivate a user and sign out all their sessions"
    )
    user_deactivate.add_argument("--email", required=True)
    user_deactivate.set_defaults(func=_user_deactivate)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except ConfigError as error:
        print(error, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
