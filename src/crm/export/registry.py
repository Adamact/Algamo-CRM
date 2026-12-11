"""What the organization backup contains (#64): one exporter per CSV file.

Other epics add their tables with `register_backup_exporter` without touching the backup
code. An exporter names a table; its columns are read from the database at export time,
minus `exclude` and minus every column the deny list matches, which no exporter can
override: no token, secret, password, hash or session value ever leaves the server.
Email bodies are not exported (the MAIL tables are not registered).

    register_backup_exporter("notes.csv", "notes")
    register_backup_exporter("merge_operations.csv", "merge_operations",
                             exclude={"survivor_snapshot", "merged_snapshot"})
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass

DENY = re.compile(r"token|secret|password|hash|refresh|access_key|session", re.IGNORECASE)
_IDENTIFIER = re.compile(r"^[a-z][a-z0-9_]*$")
_FILE = re.compile(r"^[a-z][a-z0-9_]*\.csv$")


class BackupRegistryError(ValueError):
    """An invalid or duplicate exporter."""


@dataclass(frozen=True)
class BackupExporter:
    file: str
    table: str
    # Columns never exported (snapshots, staging values); the deny list applies on top.
    exclude: frozenset[str] = frozenset()
    # Expand the `custom_fields` jsonb into one `cf_<key>` column per definition (#47).
    custom_object_type: str | None = None
    # What the file holds, for README.txt: (Swedish, English).
    describe: tuple[str, str] = ("", "")
    # The column that scopes rows to the organization (always filtered explicitly).
    org_column: str = "organization_id"

    def allowed(self, columns: Iterable[str]) -> list[str]:
        """`columns` (in table order) without excluded and denied ones."""
        return [c for c in columns if c not in self.exclude and not DENY.search(c)]


BACKUP_EXPORTERS: dict[str, BackupExporter] = {}


def register_backup_exporter(
    file: str,
    table: str,
    *,
    exclude: Iterable[str] = (),
    custom_object_type: str | None = None,
    describe: tuple[str, str] = ("", ""),
) -> BackupExporter:
    if not _FILE.match(file) or not _IDENTIFIER.match(table):
        raise BackupRegistryError(f"invalid exporter {file!r} for {table!r}")
    if file in BACKUP_EXPORTERS:
        raise BackupRegistryError(f"{file!r} is already registered")
    exporter = BackupExporter(
        file=file,
        table=table,
        exclude=frozenset(exclude),
        custom_object_type=custom_object_type,
        describe=describe,
    )
    BACKUP_EXPORTERS[file] = exporter
    return exporter


# --- the CRM's own tables --------------------------------------------------------------------

register_backup_exporter(
    "companies.csv",
    "companies",
    custom_object_type="company",
    describe=("Företag, även i papperskorgen och sammanslagna", "Companies, incl. trash"),
)
register_backup_exporter(
    "contacts.csv",
    "people",
    custom_object_type="person",
    describe=("Kontaktpersoner, även i papperskorgen", "Contacts, incl. trash"),
)
register_backup_exporter(
    "contact_emails.csv", "person_emails", describe=("Kontaktpersoners e-post", "Contact emails")
)
register_backup_exporter(
    "deals.csv",
    "deals",
    custom_object_type="deal",
    describe=("Affärer, även i papperskorgen", "Deals, incl. trash"),
)
register_backup_exporter(
    "deal_contributions.csv", "deal_contributions", describe=("Bidrag", "Deal contributions")
)
register_backup_exporter("notes.csv", "notes", describe=("Anteckningar", "Notes"))
register_backup_exporter(
    "note_links.csv", "note_links", describe=("Anteckningarnas kopplingar", "Note links")
)
register_backup_exporter("tasks.csv", "tasks", describe=("Uppgifter", "Tasks"))
register_backup_exporter(
    "task_links.csv", "task_links", describe=("Uppgifternas kopplingar", "Task links")
)
register_backup_exporter("tags.csv", "tags", describe=("Taggar", "Tags"))
register_backup_exporter(
    "company_tags.csv", "company_tags", describe=("Företagens taggar", "Company tags")
)
register_backup_exporter(
    "contact_tags.csv", "person_tags", describe=("Kontaktpersoners taggar", "Contact tags")
)
register_backup_exporter("pipelines.csv", "pipelines", describe=("Pipelines", "Pipelines"))
register_backup_exporter(
    "pipeline_stages.csv", "pipeline_stages", describe=("Steg i pipelines", "Pipeline stages")
)
register_backup_exporter(
    "field_options.csv", "field_options", describe=("Alternativ i listfält", "Select options")
)
register_backup_exporter(
    "sponsorship_packages.csv",
    "sponsorship_packages",
    describe=("Sponsorpaket", "Sponsorship packages"),
)
register_backup_exporter(
    "sponsor_obligations.csv",
    "sponsor_obligations",
    describe=("Motprestationer", "Sponsor obligations"),
)
register_backup_exporter("follow_ups.csv", "follow_ups", describe=("Uppföljningar", "Follow-ups"))
register_backup_exporter("saved_views.csv", "saved_views", describe=("Sparade vyer", "Saved views"))
register_backup_exporter(
    "field_history.csv",
    "record_events",
    describe=("Fälthistorik: varje ändring av varje post", "Field history of every record"),
)
register_backup_exporter("audit_log.csv", "audit_log", describe=("Granskningslogg", "Audit log"))
register_backup_exporter(
    "import_batches.csv",
    "import_batches",
    describe=("Importer (bara metadata, aldrig filernas värden)", "Imports (metadata only)"),
)
register_backup_exporter(
    "import_sources.csv",
    "import_sources",
    describe=("Importerade filer (namn och mappning)", "Imported files (name, mapping)"),
)
register_backup_exporter(
    "merge_operations.csv",
    "merge_operations",
    exclude={"survivor_snapshot", "merged_snapshot"},
    describe=("Sammanslagningar (utan ögonblicksbilder)", "Merges (without snapshots)"),
)
