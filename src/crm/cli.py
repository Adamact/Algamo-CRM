"""The `crm` command line entry point. Later issues add subcommands here."""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from uuid import UUID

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
    )
    return 0


def _worker(args: argparse.Namespace) -> int:
    from crm.core.db import UnsafeDatabaseRole
    from crm.worker import main as worker_main

    try:
        return worker_main.run(get_settings())
    except UnsafeDatabaseRole as error:
        print(f"crm worker: {error}", file=sys.stderr)
        return 1


def _parse_job_args(pairs: list[str]) -> dict[str, str]:
    arguments: dict[str, str] = {}
    for pair in pairs:
        key, sep, value = pair.partition("=")
        if not sep or not key.isidentifier():
            raise ValueError(f"--arg must be key=value, got {pair!r}")
        arguments[key] = value
    return arguments


def _enqueue(args: argparse.Namespace) -> int:
    import asyncio

    from crm.worker.job import JobArgumentError
    from crm.worker.queue import JobQueue, QueueUnavailable, job_arguments

    try:
        org_id = UUID(args.org) if args.org is not None else None
        kwargs = _parse_job_args(args.arg)
        # Validate before touching Redis, so unknown names fail without a connection.
        job_arguments(args.job_name, org_id, kwargs)
    except (ValueError, JobArgumentError) as error:
        print(f"crm enqueue: {error}", file=sys.stderr)
        return 2

    async def _run() -> str | None:
        queue = JobQueue(get_settings().redis_url.get_secret_value())
        await queue.open()
        try:
            return await queue.enqueue(args.job_name, org_id=org_id, _job_id=args.job_id, **kwargs)
        finally:
            await queue.close()

    try:
        job_id = asyncio.run(_run())
    except (QueueUnavailable, OSError, ConnectionError) as error:
        print(f"crm enqueue: Redis unavailable ({type(error).__name__})", file=sys.stderr)
        return 1
    except Exception as error:
        if type(error).__module__.startswith("redis"):
            print(f"crm enqueue: Redis unavailable ({type(error).__name__})", file=sys.stderr)
            return 1
        raise
    if job_id is None:
        print("already queued (same --job-id); not enqueued again")
    else:
        print(f"enqueued {args.job_name} as {job_id}")
    return 0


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

    worker = sub.add_parser("worker", help="run the background worker (arq + Redis)")
    worker.set_defaults(func=_worker)

    enqueue = sub.add_parser("enqueue", help="enqueue a registered background job (dev/ops)")
    enqueue.add_argument("job_name", help="registered job name, e.g. heartbeat")
    enqueue.add_argument("--org", default=None, help="organization id (org-scoped jobs)")
    enqueue.add_argument(
        "--arg",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="job argument (ids only); repeatable",
    )
    enqueue.add_argument("--job-id", default=None, help="deduplication id (_job_id)")
    enqueue.set_defaults(func=_enqueue)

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
