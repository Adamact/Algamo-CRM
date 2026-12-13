"""The `crm` command line entry point. Later issues add subcommands here."""

import argparse
import asyncio
import getpass
import sys
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Any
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


def _user_reset_link(args: argparse.Namespace) -> int:
    """Print a single-use password reset link (60 minutes). The CRM never emails it (R1):
    the admin shares it with the user themselves."""
    from crm.auth import password_reset, users

    settings = get_settings()

    async def run() -> int:
        async with await _user_connection() as conn:
            user = await users.get_by_email(conn, args.email)
            if user is None or not user.is_active:
                print("No active user with that email.", file=sys.stderr)
                return 1
            token = await password_reset.create_reset_link(conn, user.id)
            await conn.commit()
        print(password_reset.reset_url(settings.app_base_url, token))
        print("Valid for 60 minutes, once. Share it with the user yourself.", file=sys.stderr)
        return 0

    return _run_async(run)


def _user_show(args: argparse.Namespace) -> int:
    """Print a user's id and whether it is a platform admin: the id is what goes into
    PLATFORM_ADMIN_USER_IDS (never the email address)."""
    from crm.auth import users

    settings = get_settings()

    async def run() -> int:
        async with await _user_connection() as conn:
            user = await users.get_by_email(conn, args.email)
        if user is None:
            print("No user with that email.", file=sys.stderr)
            return 1
        admin = user.id in settings.platform_admin_ids
        print(f"id:             {user.id}")
        print(f"active:         {'yes' if user.is_active else 'no'}")
        print(f"platform admin: {'yes' if admin else 'no'}")
        if not admin:
            print(
                "To make this user platform admin, add the id to PLATFORM_ADMIN_USER_IDS"
                " in the env file and restart the API.",
                file=sys.stderr,
            )
        return 0

    return _run_async(run)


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


def _db_seed(args: argparse.Namespace) -> int:
    from crm.seed import runner

    settings = get_settings()
    try:
        # Refuses production before any connection is opened.
        target = runner.check_target(settings)
    except runner.SeedRefused as error:
        print(f"crm db-seed: {error}", file=sys.stderr)
        return 2

    async def run() -> int:
        try:
            result = await runner.run_seed(target, seed=args.seed, size=args.size, reset=args.reset)
        except runner.SeedError as error:
            print(f"crm db-seed: {error}", file=sys.stderr)
            return 1
        print(
            f"Seeded {', '.join(result.seeders)} (seed {args.seed}, size {args.size})"
            f" in {result.seconds:.1f} s."
        )
        organization = None
        for user in result.users:
            if user.organization != organization:
                organization = user.organization
                print()
                print(organization)
            status = "" if user.status == "active" else " (former member)"
            print(f"  {user.email:<44} {user.role}{status}")
        print()
        print(
            "Password: SEED_USER_PASSWORD, or the dev default in docs/seeding.md."
            " Test login (ENABLE_TEST_LOGIN=true) needs only the email."
        )
        return 0

    return _run_async(run)


def _ops_check_isolation(args: argparse.Namespace) -> int:
    from crm.ops.isolation import run_checks

    async def run() -> int:
        checks = await run_checks(get_settings())
        for check in checks:
            print(check.line())
        return 0 if all(check.ok for check in checks) else 1

    return _run_async(run)


def _org_create(args: argparse.Namespace) -> int:
    """Create an organization and print its owner invitation link (#28). Nothing is sent
    (R1): share the link yourself."""
    # Registers the hooks for new organizations: template seeding (#35) and the default
    # working-day and follow-up settings (#86).
    import crm.follow_ups
    import crm.kunder  # noqa: F401
    from crm.core.db import Database
    from crm.core.errors import ApiError
    from crm.tenant.org_creation import NewOrganization, create_organization, suggest_slug

    settings = get_settings()

    async def run() -> int:
        db = Database(settings.database_url.get_secret_value(), max_size=2)
        await db.open()
        try:
            slug = args.slug or await suggest_slug(db, args.name)
            created = await create_organization(
                db,
                NewOrganization(
                    name=args.name,
                    slug=slug,
                    kind=args.kind,
                    locale=args.locale,
                    template=args.template,
                    owner_email=args.owner_email,
                ),
                admin_user_id=None,
            )
        except ApiError as error:
            print(
                f"Could not create the organization: {error.code} {error.details}", file=sys.stderr
            )
            return 1
        finally:
            await db.close()
        print(f"Created organization {created.name} ({created.slug}, {created.id}).")
        print(f"Owner invitation for {created.invitation_email} (valid 14 days, nothing was sent):")
        print(created.invitation_link(settings.app_base_url))
        return 0

    return _run_async(run)


def _user_revoke_sessions(args: argparse.Namespace) -> int:
    """End every session of a (compromised) account (#107); one audit row, no PII."""
    from crm.audit.service import log_platform_audit
    from crm.auth import sessions
    from crm.auth.events import ACTOR_CLI, emit_auth_event
    from crm.core.text import normalize_email

    get_settings()

    async def run() -> int:
        async with await _user_connection() as conn:
            cur = await conn.execute(
                "select id from users where email = %s", (normalize_email(args.email),)
            )
            row = await cur.fetchone()
            if row is None:
                print("No user with that email.", file=sys.stderr)
                return 1
            count = await sessions.revoke_user_sessions(conn, row["id"], "operator")
            await log_platform_audit(
                conn,
                "auth.sessions_revoked_by_operator",
                actor_user_id=None,
                metadata={"user_id": str(row["id"]), "count": count},
            )
            await conn.commit()
        emit_auth_event("auth.sessions_revoked", row["id"], reason="operator", actor=ACTOR_CLI)
        print(f"Revoked {count} session(s) of user {row['id']}.")
        return 0

    return _run_async(run)


def _secrets_reencrypt(args: argparse.Namespace) -> int:
    """Re-encrypt every registered secret column with the newest key (#108)."""
    import crm.inbound.endpoints
    import crm.mail.repo.credentials
    import crm.meetings.state  # noqa: F401 - registers the calendar delta link columns
    from crm.core.db import Database
    from crm.security.keyring import KeyringError, keyring_from_settings
    from crm.security.reencrypt import reencrypt_all

    settings = get_settings()
    try:
        keyring = keyring_from_settings(settings)
    except KeyringError as error:
        print(f"secrets-reencrypt: {error}", file=sys.stderr)
        return 1

    async def run() -> int:
        db = Database(settings.database_url.get_secret_value(), max_size=2)
        await db.open()
        try:
            result = await reencrypt_all(db, keyring, dry_run=args.dry_run)
        finally:
            await db.close()
        label = "would re-encrypt" if args.dry_run else "re-encrypted"
        if not result.columns:
            print("No encrypted columns are registered.")
        for name, counts in result.columns.items():
            print(
                f"{name}: {label} {counts.rotated}, already current {counts.current},"
                f" failed {counts.failed}, locked (next run) {counts.skipped_locked}"
            )
        return 1 if any(c.failed for c in result.columns.values()) else 0

    return _run_async(run)


def _kunder_seed(args: argparse.Namespace) -> int:
    """Seed an existing organization from a Kunder template (#35). Idempotent: options the
    organization already has, renamed or deactivated ones included, stay as they are."""
    from crm.core.db import Database
    from crm.kunder.templates import seed_kunder_defaults
    from crm.tenant.org_creation import organization_by_slug
    from crm.tenant.tx import system_tx

    settings = get_settings()

    async def run() -> int:
        db = Database(settings.database_url.get_secret_value(), max_size=2)
        await db.open()
        try:
            org = await organization_by_slug(db, args.org)
            if org is None:
                print(f"No organization with the slug {args.org!r}.", file=sys.stderr)
                return 1
            async with system_tx(db, org["id"], source="system") as conn:
                await seed_kunder_defaults(conn, org["id"], args.template)
        finally:
            await db.close()
        print(f"Seeded {org['name']} with the {args.template} template.")
        return 0

    return _run_async(run)


def _apply_field_template(args: argparse.Namespace) -> int:
    """Apply a custom field template (#47) to one organization as the system actor.
    Idempotent. The slug is an argument, never committed (R2)."""
    import crm.kunder  # noqa: F401 - registers the entities and templates
    from crm.core.db import Database
    from crm.kunder.field_templates import (
        SystemContext,
        UnknownFieldTemplate,
        apply_field_template,
    )
    from crm.tenant.org_creation import organization_by_slug
    from crm.tenant.tx import system_tx

    settings = get_settings()

    async def run() -> int:
        db = Database(settings.database_url.get_secret_value(), max_size=2)
        await db.open()
        try:
            org = await organization_by_slug(db, args.org)
            if org is None:
                print(f"No organization with the slug {args.org!r}.", file=sys.stderr)
                return 1
            try:
                async with system_tx(db, org["id"], source="system") as conn:
                    result = await apply_field_template(
                        conn,
                        SystemContext.for_org(org["id"]),
                        args.template,  # type: ignore[arg-type]
                    )
            except UnknownFieldTemplate:
                print(f"No field template named {args.template!r}.", file=sys.stderr)
                return 1
        finally:
            await db.close()
        print(
            f"Applied {args.template} to {org['name']}: {result['created']} created,"
            f" {result['existing']} already there."
        )
        return 0

    return _run_async(run)


def _quotes_backfill(args: argparse.Namespace) -> int:
    """Create a sent quote for every deal already in "Offert skickad" without one (#119).
    Idempotent; `--dry-run` writes nothing. The organization is an id or a slug, given on
    the command line and never committed (R2)."""
    import crm.kunder  # noqa: F401 - registers the entities
    from crm.core.db import Database
    from crm.kunder.quote_backfill import backfill_quotes
    from crm.tenant.org_creation import organization_by_slug

    settings = get_settings()

    async def run() -> int:
        db = Database(settings.database_url.get_secret_value(), max_size=2)
        await db.open()
        try:
            try:
                org_id = UUID(args.org)
            except ValueError:
                org = await organization_by_slug(db, args.org)
                if org is None:
                    print(f"No organization with the slug {args.org!r}.", file=sys.stderr)
                    return 1
                org_id = org["id"]
            result = await backfill_quotes(db, org_id, dry_run=args.dry_run)
        finally:
            await db.close()
        verb = "Would create" if args.dry_run else "Created"
        for deal_id, name, sent_at, number in result.created:
            print(
                f"{verb} {number or 'a quote'} for deal {deal_id} ({name}), sent {sent_at:%Y-%m-%d}"
            )
        for deal_id, name, reason in result.skipped:
            print(f"Skipped deal {deal_id} ({name}): {reason}")
        print(f"{verb} {len(result.created)} quotes; skipped {len(result.skipped)} deals.")
        return 0

    return _run_async(run)


def _backfill_stage_transitions(args: argparse.Namespace) -> int:
    """Build the stage transition log (#98) from the deals' field history, for one
    organization (an id or a slug, given on the command line, never committed: R2) or for
    every organization that is not archived. Idempotent."""
    from crm.core.db import Database
    from crm.dashboard.stage_transitions import backfill, organizations
    from crm.tenant.org_creation import organization_by_slug

    settings = get_settings()

    async def run() -> int:
        db = Database(settings.database_url.get_secret_value(), max_size=2)
        await db.open()
        try:
            if args.org is None:
                org_ids = await organizations(db)
            else:
                try:
                    org_ids = [UUID(args.org)]
                except ValueError:
                    org = await organization_by_slug(db, args.org)
                    if org is None:
                        print(f"No organization with the slug {args.org!r}.", file=sys.stderr)
                        return 1
                    org_ids = [org["id"]]
            added = await backfill(db, org_ids)
        finally:
            await db.close()
        for org_id, count in added.items():
            print(f"{org_id}: {count} transitions added")
        print(f"Added {sum(added.values())} transitions in {len(added)} organizations.")
        return 0

    return _run_async(run)


def _gdpr_replay_erasures(args: argparse.Namespace) -> int:
    """Erase again, from the journal, what a restored backup brought back (#116)."""
    from crm.core.db import Database
    from crm.gdpr.email_hash import SuppressionKeyMissing
    from crm.gdpr.replay import replay

    settings = get_settings()

    async def run() -> int:
        db = Database(settings.database_url.get_secret_value(), max_size=2)
        await db.open()
        try:
            report = await replay(db, settings, args.since, args.journal)
        except SuppressionKeyMissing:
            print("Set GDPR_SUPPRESSION_KEY before replaying erasures.", file=sys.stderr)
            return 1
        finally:
            await db.close()
        print(
            f"Journal entries since {args.since.isoformat()}: {report.entries}."
            f" Contacts erased again: {report.contacts_erased}."
            f" Suppressions added: {report.suppressions_added}."
        )
        if report.organizations_purged:
            print(f"Offboarded organizations deleted again: {report.organizations_purged}.")
        if report.organizations_missing:
            print(f"Entries of organizations not in this database: {report.organizations_missing}.")
        if report.damaged_lines:
            print(
                f"WARNING: {report.damaged_lines} journal line(s) could not be read.",
                file=sys.stderr,
            )
            return 1
        return 0

    return _run_async(run)


def _org_offboard(args: argparse.Namespace) -> int:
    """Start offboarding an organization (#118): read-only now, deleted in 30 days."""
    from crm.core.db import Database
    from crm.tenant.offboarding import OffboardingError, start

    settings = get_settings()

    async def run() -> int:
        db = Database(settings.database_url.get_secret_value(), max_size=2)
        await db.open()
        try:
            started = await start(
                db, args.org_id, operator=args.operator or getpass.getuser(), waiver=args.waiver
            )
        except OffboardingError as error:
            print(str(error), file=sys.stderr)
            return 1
        finally:
            await db.close()
        print(
            f"Offboarding started. Memberships ended: {started.memberships_ended}."
            f" Invitations revoked: {started.invitations_revoked}."
            f" Deletion scheduled for {started.scheduled_at.isoformat()}."
        )
        return 0

    return _run_async(run)


def _org_set_gdpr_role(args: argparse.Namespace) -> int:
    """Set an organization's GDPR role (#114): `controller_self` for Älgamo's own."""
    from crm.core.db import Database
    from crm.legal.gdpr_role import GdprRoleError, set_gdpr_role

    settings = get_settings()

    async def run() -> int:
        db = Database(settings.database_url.get_secret_value(), max_size=2)
        await db.open()
        try:
            old = await set_gdpr_role(
                db, args.org_id, args.gdpr_role, operator=args.operator or getpass.getuser()
            )
        except GdprRoleError as error:
            print(str(error), file=sys.stderr)
            return 1
        finally:
            await db.close()
        if old == args.gdpr_role:
            print(f"Unchanged: the GDPR role is already {args.gdpr_role}.")
        else:
            print(f"GDPR role changed from {old} to {args.gdpr_role}.")
        return 0

    return _run_async(run)


def _org_cancel_offboarding(args: argparse.Namespace) -> int:
    from crm.core.db import Database
    from crm.tenant.offboarding import OffboardingError, cancel

    settings = get_settings()

    async def run() -> int:
        db = Database(settings.database_url.get_secret_value(), max_size=2)
        await db.open()
        try:
            restored = await cancel(db, args.org_id)
        except OffboardingError as error:
            print(str(error), file=sys.stderr)
            return 1
        finally:
            await db.close()
        print(f"Offboarding cancelled. Memberships restored: {restored}.")
        return 0

    return _run_async(run)


def _org_deletion_certificate(args: argparse.Namespace) -> int:
    """Write "Intyg om radering" (#118). The operator sends it from their own mail (R1)."""
    from crm.core.db import Database
    from crm.tenant.offboarding import OffboardingError, certificate_html, certificate_row

    settings = get_settings()

    async def run() -> int:
        db = Database(settings.database_url.get_secret_value(), max_size=2)
        await db.open()
        try:
            row = await certificate_row(db, args.org_id)
        except OffboardingError as error:
            print(str(error), file=sys.stderr)
            return 1
        finally:
            await db.close()
        args.out.write_text(certificate_html(row), encoding="utf-8")
        print(f"Wrote {args.out}.")
        return 0

    return _run_async(run)


def _ops_record_restore(args: argparse.Namespace) -> int:
    """One `ops.restore` audit row per organization after a restore from backup (#110)."""
    from crm.ops.restore import UnknownOrganization, record_restore

    get_settings()
    operator = (args.operator or getpass.getuser()).strip()
    if not operator:
        print("An operator name is needed (--operator).", file=sys.stderr)
        return 1

    async def run() -> int:
        async with await _user_connection() as conn:
            try:
                count = await record_restore(conn, args.orgs, args.restore_point, operator)
            except UnknownOrganization as unknown:
                await conn.rollback()
                print(
                    f"No organization {unknown.organization_id}; nothing recorded.",
                    file=sys.stderr,
                )
                return 1
            await conn.commit()
        print(f"Recorded the restore in the audit log of {count} organization(s).")
        return 0

    return _run_async(run)


def _restore_point(value: str) -> Any:
    from datetime import datetime

    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise argparse.ArgumentTypeError(f"not an ISO 8601 time: {value}") from None
    if parsed.tzinfo is None:
        raise argparse.ArgumentTypeError("give the time zone, e.g. 2026-12-01T01:30:00Z")
    return parsed


def _ops_status(args: argparse.Namespace) -> int:
    from crm.ops import status

    result = status.collect(args.deploy_state, args.backup_state, _job_heartbeats())
    print(status.render(result))
    return 0 if result.ok else 1


def _job_heartbeats() -> list[dict[str, Any]] | None:
    """The job_heartbeats rows (#105), or None when settings or the database are not
    available (ops-status must still report deploy and backup)."""

    async def read() -> list[dict[str, Any]]:
        async with await _user_connection() as conn:
            cur = await conn.execute("select * from job_heartbeats")
            rows: list[dict[str, Any]] = await cur.fetchall()
            return rows

    try:
        return asyncio.run(read())
    except Exception:
        return None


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

    ops_isolation = sub.add_parser(
        "ops-check-isolation",
        help="verify the CRM's DB role and Redis user cannot reach beyond the CRM (#106)",
    )
    ops_isolation.set_defaults(func=_ops_check_isolation)

    revoke_sessions = sub.add_parser(
        "user-revoke-sessions",
        help="end every session of an account, e.g. a compromised one (#107)",
    )
    revoke_sessions.add_argument("--email", required=True)
    revoke_sessions.set_defaults(func=_user_revoke_sessions)

    reencrypt = sub.add_parser(
        "secrets-reencrypt",
        help="re-encrypt stored secrets with the newest TOKEN_ENCRYPTION_KEYS key (#108)",
    )
    reencrypt.add_argument("--dry-run", action="store_true", help="print counts only")
    reencrypt.set_defaults(func=_secrets_reencrypt)

    org_create = sub.add_parser(
        "org-create",
        help="create an organization and print its first owner's invitation link (#28)",
    )
    org_create.add_argument("--name", required=True)
    org_create.add_argument("--slug", help="default: generated from the name")
    org_create.add_argument(
        "--kind", choices=("company", "association", "other"), default="company"
    )
    org_create.add_argument(
        "--template", choices=("sales_b2b", "sponsorship", "empty"), default="empty"
    )
    org_create.add_argument("--locale", choices=("sv", "en"), default="sv")
    org_create.add_argument("--owner-email", required=True)
    org_create.set_defaults(func=_org_create)

    kunder_seed = sub.add_parser(
        "kunder-seed",
        help="seed an existing organization's Kunder options from a template (#35)",
    )
    kunder_seed.add_argument("--org", required=True, help="the organization's slug")
    kunder_seed.add_argument(
        "--template", choices=("sales_b2b", "sponsorship", "empty"), required=True
    )
    kunder_seed.set_defaults(func=_kunder_seed)

    field_template = sub.add_parser(
        "apply-field-template",
        help="apply a custom field template to an organization (idempotent, #47)",
    )
    field_template.add_argument("--org", required=True, help="the organization's slug")
    field_template.add_argument("--template", required=True, help="the template's name")
    field_template.set_defaults(func=_apply_field_template)

    quotes_backfill = sub.add_parser(
        "quotes-backfill",
        help="create a sent quote for each deal in the Offert skickad stage without one (#119)",
    )
    quotes_backfill.add_argument("--org", required=True, help="the organization's id or slug")
    quotes_backfill.add_argument(
        "--dry-run", action="store_true", help="print what would be created; write nothing"
    )
    quotes_backfill.set_defaults(func=_quotes_backfill)

    stage_transitions = sub.add_parser(
        "backfill-stage-transitions",
        help="build the deal stage transition log from field history (#98); idempotent",
    )
    stage_transitions.add_argument(
        "--org", default=None, help="the organization's id or slug (default: every organization)"
    )
    stage_transitions.set_defaults(func=_backfill_stage_transitions)

    ops_status = sub.add_parser(
        "ops-status", help="last deploy and last backup on the server (exit 1 on a warning)"
    )
    ops_status.add_argument("--deploy-state", type=Path, default=Path("/var/lib/crm/deployed.json"))
    ops_status.add_argument(
        "--backup-state", type=Path, default=Path("/var/lib/crm-backup/status.json")
    )
    ops_status.set_defaults(func=_ops_status)

    record_restore = sub.add_parser(
        "ops-record-restore",
        help="write the ops.restore audit entry for each organization a restore affected (#110)",
    )
    record_restore.add_argument(
        "--org", action="append", type=UUID, required=True, dest="orgs", metavar="ORG_ID"
    )
    record_restore.add_argument(
        "--restore-point",
        type=_restore_point,
        required=True,
        help="the time the data was restored to, ISO 8601 with zone (2026-12-01T01:30:00Z)",
    )
    record_restore.add_argument("--operator", help="who ran the restore (default: the OS user)")
    record_restore.set_defaults(func=_ops_record_restore)

    replay_erasures = sub.add_parser(
        "gdpr-replay-erasures",
        help="after a restore: erase again every person erased since the restore point (#116)",
    )
    replay_erasures.add_argument(
        "--since",
        type=_restore_point,
        required=True,
        help="the restore point, ISO 8601 with zone (2026-12-01T01:30:00Z)",
    )
    replay_erasures.add_argument(
        "--journal", type=Path, default=None, help="journal directory (default: GDPR_JOURNAL_DIR)"
    )
    replay_erasures.set_defaults(func=_gdpr_replay_erasures)

    db_status = sub.add_parser("db-status", help="list applied and pending migrations")
    db_status.add_argument("--dir", type=Path, default=None, help=dir_help)
    db_status.set_defaults(func=_db_status)

    db_seed = sub.add_parser(
        "db-seed", help="fill the database with fictional demo data (never production)"
    )
    db_seed.add_argument(
        "--reset", action="store_true", help="empty all tables first (not schema_migrations)"
    )
    db_seed.add_argument("--size", choices=["small", "medium", "large"], default="small")
    db_seed.add_argument("--seed", type=int, default=42, help="random seed (default 42)")
    db_seed.set_defaults(func=_db_seed)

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

    user_reset_link = sub.add_parser(
        "user-reset-link", help="print a single-use password reset link (nothing is emailed)"
    )
    user_reset_link.add_argument("--email", required=True)
    user_reset_link.set_defaults(func=_user_reset_link)

    org_offboard = sub.add_parser(
        "org-offboard",
        help="start offboarding an organization: read-only now, deleted after 30 days (#118)",
    )
    org_offboard.add_argument("org_id", type=UUID)
    org_offboard.add_argument(
        "--waiver",
        help="why offboarding goes ahead without an organization export from the last 30 days",
    )
    org_offboard.add_argument(
        "--operator", help="label for the tombstone (default: the OS account running this)"
    )
    org_offboard.set_defaults(func=_org_offboard)

    org_gdpr_role = sub.add_parser(
        "org-set-gdpr-role",
        help="set an organization's GDPR role: controller_self for Älgamo's own (#114)",
    )
    org_gdpr_role.add_argument("org_id", type=UUID)
    org_gdpr_role.add_argument(
        "gdpr_role", metavar="role", choices=["controller_self", "customer_controller"]
    )
    org_gdpr_role.add_argument(
        "--operator", help="label for the audit entry (default: the OS account running this)"
    )
    org_gdpr_role.set_defaults(func=_org_set_gdpr_role)

    org_cancel = sub.add_parser(
        "org-cancel-offboarding", help="cancel an organization's offboarding (#118)"
    )
    org_cancel.add_argument("org_id", type=UUID)
    org_cancel.set_defaults(func=_org_cancel_offboarding)

    org_certificate = sub.add_parser(
        "org-deletion-certificate",
        help='write "Intyg om radering" for a deleted organization (HTML; nothing is emailed)',
    )
    org_certificate.add_argument("org_id", type=UUID)
    org_certificate.add_argument("--out", type=Path, required=True, help="the HTML file to write")
    org_certificate.set_defaults(func=_org_deletion_certificate)

    user_show = sub.add_parser(
        "user-show", help="print a user's id and whether it is platform admin"
    )
    user_show.add_argument("--email", required=True)
    user_show.set_defaults(func=_user_show)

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
