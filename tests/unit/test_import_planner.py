"""The import planner's decisions (#59), without a database: staged rows built by the
staging code itself, existing records given as in-memory indexes."""

import csv
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from crm.dedupe.matcher import CompanyIndex, Existing, PersonIndex
from crm.imports import staging
from crm.imports.plan_rows import Row
from crm.imports.planner import Options, Planner, merged_values

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "import"

CONTACTS_WITH_COMPANY = {
    "version": 1,
    "columns": {
        "c0": {"entity": "company", "field": "name"},
        "c1": {"entity": "company", "field": "org_number"},
        "c2": {"entity": "contact", "field": "first_name"},
        "c3": {"entity": "contact", "field": "last_name"},
        "c4": {"entity": "contact", "field": "email"},
        "c5": {"entity": "contact", "field": "phone"},
        "c6": {"entity": "contact", "field": "job_title"},
    },
}

# A free-mail address, built at run time (R2: no real address in the repository).
FREE_MAIL = "@" + "gmail.com"


def staged(
    shape: str,
    mapping: Mapping[str, Any],
    table: Iterable[tuple[int, Mapping[str, Any]]],
    *,
    position: int = 0,
    file_name: str = "kunder.csv",
    sheet: str | None = None,
) -> list[Row]:
    source = uuid4()
    columns = staging.mapped_columns(mapping, shape)
    rows = []
    for number, cells in table:
        for part in staging.stage_row(shape, columns, cells):
            rows.append(
                Row(
                    id=uuid4(),
                    source_id=source,
                    position=position,
                    file_name=file_name,
                    sheet_name=sheet,
                    number=number,
                    entity=part.entity_type,
                    group_key=f"{source}:{number}",
                    values=part.values,
                    issues=part.issues,
                )
            )
    return rows


def cells(*values: str) -> dict[str, str]:
    return {f"c{i}": v for i, v in enumerate(values) if v}


def run(
    rows: Sequence[Row],
    *,
    options: Options | None = None,
    ignored: frozenset[str] = frozenset(),
    companies: CompanyIndex | None = None,
    people: PersonIndex | None = None,
    people_by_name: Mapping[tuple[UUID, str], list[Existing]] | None = None,
    deals_by_name: Mapping[tuple[UUID, str], list[Existing]] | None = None,
    overrides: Mapping[UUID, Existing] | None = None,
) -> Planner:
    planner = Planner(rows, options or Options(), ignored)
    planner.override_records.update(overrides or {})
    planner.plan_companies(companies or CompanyIndex())
    planner.link(companies or CompanyIndex())
    planner.plan_contacts(people or PersonIndex(), people_by_name or {})
    planner.plan_deals(deals_by_name or {})
    return planner


def find(rows: Sequence[Row], number: int, entity: str) -> Row:
    return next(r for r in rows if r.number == number and r.entity == entity)


def codes(planner: Planner, row: Row) -> list[str]:
    return [issue["code"] for issue in planner.plans[row.id].issues]


def company(name: str, *, org: str | None = None, domain: str | None = None, deleted=False):
    return Existing(uuid4(), "company", name, deleted, org_number=org, domain=domain)


def person(name: str, *, deleted: bool = False, company_id: UUID | None = None) -> Existing:
    return Existing(uuid4(), "person", name, deleted, company_id=company_id)


def index_companies(*records: Existing, names: Mapping[str, list[Existing]] = {}) -> CompanyIndex:
    index = CompanyIndex()
    for record in records:
        if record.org_number:
            index.by_org_number[record.org_number] = record
        if record.domain:
            index.by_domain[record.domain].append(record)
    for key, found in names.items():
        index.by_name[key].extend(found)
    return index


def dubbletter_rows() -> list[Row]:
    with (FIXTURES / "dubbletter.csv").open(encoding="utf-8-sig", newline="") as handle:
        table = list(csv.reader(handle, delimiter=";"))
    return staged(
        "contacts_with_company",
        CONTACTS_WITH_COMPANY,
        [(number, cells(*values)) for number, values in enumerate(table[1:], start=2)],
        file_name="dubbletter.csv",
    )


# --- in the batch ------------------------------------------------------------------------


def test_dubbletter_groups_duplicates_by_email_org_number_and_domain() -> None:
    rows = dubbletter_rows()
    planner = run(rows)
    plans = planner.plans

    # Exempel Grossisten: org.nr with and without the hyphen, "AB" and "Aktiebolag", and a
    # row without org.nr on the same domain (from Ida's work email) are one company.
    grossisten = find(rows, 2, "company")
    assert plans[grossisten.id].action == "create"
    for number in (3, 4, 5):
        duplicate = plans[find(rows, number, "company").id]
        assert (duplicate.action, duplicate.reason) == ("skip", "in_batch")
        assert duplicate.record_id == grossisten.id
        assert "in_batch_conflict" not in [i["code"] for i in duplicate.issues]

    # Åsa twice (email in another case): the second row is a duplicate whose phone and
    # title differ, so it shows both values until the user picks.
    asa = plans[find(rows, 3, "contact").id]
    assert (asa.action, asa.reason) == ("skip", "in_batch")
    conflicts = {i["field"]: i for i in asa.issues if i["code"] == "in_batch_conflict"}
    assert set(conflicts) == {"phone", "job_title"}
    assert conflicts["phone"]["params"]["other"] == "+46701740605"
    assert conflicts["phone"]["params"]["row"] == 2
    assert conflicts["job_title"]["severity"] == "error"

    # The exact duplicate row is skipped without conflicts.
    bjorn_again = plans[find(rows, 8, "contact").id]
    assert bjorn_again.reason == "in_batch"
    assert not [i for i in bjorn_again.issues if i["code"] == "in_batch_conflict"]

    # Every contact links to its row's company, through the group's primary row.
    for number in (2, 3, 4, 5):
        contact = plans[find(rows, number, "contact").id]
        if contact.reason != "in_batch":
            assert contact.links == {"company_group_key": grossisten.group_key}


def test_a_corporate_group_on_one_domain_is_only_a_possible_duplicate() -> None:
    rows = dubbletter_rows()
    planner = run(rows)
    norr = find(rows, 6, "company")
    fastigheter = find(rows, 7, "company")
    plan = planner.plans[fastigheter.id]
    assert plan.action == "create" and plan.reason is None
    (warning,) = [i for i in plan.issues if i["code"] == "possible_duplicate"]
    assert warning["severity"] == "warning" and warning["params"]["row"] == norr.number
    # The same org.nr again is a duplicate of row 6.
    assert planner.plans[find(rows, 8, "company").id].record_id == norr.id


def test_merged_values_first_non_empty_wins_and_emails_join() -> None:
    merged = merged_values(
        [
            {"first_name": "Åsa", "phone": None, "email": "asa@ex.example", "import_note": "A"},
            {"first_name": "Asa", "phone": "+46701740606", "email": "ASA@ex.example"},
            {"job_title": "VD", "extra_email": ["asa.o@ex.example"], "import_note": "B"},
        ]
    )
    assert merged == {
        "first_name": "Åsa",
        "phone": "+46701740606",
        "job_title": "VD",
        "email": "asa@ex.example",
        "extra_email": ["asa.o@ex.example"],
        "import_note": "A\nB",
    }


def test_free_mail_never_links_or_merges_companies() -> None:
    rows = staged(
        "contacts_with_company",
        CONTACTS_WITH_COMPANY,
        [
            (2, cells("Exempel Kafé", "", "Lisa", "Holm", "lisa.holm" + FREE_MAIL)),
            (3, cells("Demo Konsult", "", "Omar", "Ali", "omar.ali" + FREE_MAIL)),
        ],
    )
    planner = run(rows)
    first, second = find(rows, 2, "company"), find(rows, 3, "company")
    assert planner.company_keys[first.id].domain is None
    assert planner.plans[first.id].action == planner.plans[second.id].action == "create"
    assert planner.plans[second.id].reason is None
    assert find(rows, 3, "contact").group_key != first.group_key
    assert planner.plans[find(rows, 3, "contact").id].links == {
        "company_group_key": second.group_key
    }


def test_an_ignored_domain_behaves_like_free_mail() -> None:
    table = [
        (2, cells("Studentkåren Exempel", "", "Lisa", "Holm", "lisa@stud.exempel.example")),
        (3, cells("Demo Konsult", "", "Omar", "Ali", "omar@stud.exempel.example")),
    ]
    rows = staged("contacts_with_company", CONTACTS_WITH_COMPANY, table)
    linked = run(rows)
    assert linked.plans[find(rows, 3, "company").id].reason == "in_batch"

    rows = staged("contacts_with_company", CONTACTS_WITH_COMPANY, table)
    ignored = run(rows, ignored=frozenset({"exempel.example"}))
    assert ignored.plans[find(rows, 3, "company").id].action == "create"
    assert ignored.plans[find(rows, 3, "company").id].reason is None


# --- existing records ------------------------------------------------------------------


CONTACTS = {
    "version": 1,
    "columns": {
        "c0": {"entity": "contact", "field": "first_name"},
        "c1": {"entity": "contact", "field": "last_name"},
        "c2": {"entity": "contact", "field": "email"},
        "c3": {"entity": "contact", "field": "company_name"},
    },
}


def test_an_email_of_an_existing_contact_updates_or_restores_it() -> None:
    live, trashed = person("Åsa Öberg"), person("Per Ström", deleted=True)
    people = PersonIndex(
        by_email={"asa.oberg@grossisten.example": live, "per.strom@grossisten.example": trashed}
    )
    table = [
        (2, cells("Åsa", "Öberg", "Asa.Oberg@Grossisten.example")),
        (3, cells("Per", "Ström", "per.strom@grossisten.example")),
        (4, cells("Ny", "Person", "ny@grossisten.example")),
    ]
    rows = staged("contacts", CONTACTS, table)
    planner = run(rows, people=people)
    assert (planner.plans[rows[0].id].action, planner.plans[rows[0].id].record_id) == (
        "update",
        live.id,
    )
    assert planner.plans[rows[0].id].reason == "email"
    assert planner.plans[rows[1].id].action == "restore_and_update"
    assert planner.plans[rows[2].id].action == "create"

    rows = staged("contacts", CONTACTS, table)
    kept = run(rows, people=people, options=Options(restore_deleted=False))
    assert (kept.plans[rows[1].id].action, kept.plans[rows[1].id].reason) == ("skip", "deleted")


def test_org_number_and_domain_on_two_records_block_the_row_until_the_user_picks() -> None:
    by_org = company("Exempel Grossisten AB", org="4321012348")
    by_domain = company("Grossisten Lager", domain="grossisten.example")
    mapping = {
        "version": 1,
        "columns": {
            "c0": {"entity": "company", "field": "name"},
            "c1": {"entity": "company", "field": "org_number"},
            "c2": {"entity": "company", "field": "website_url"},
        },
    }
    table = [(2, cells("Exempel Grossisten AB", "432101-2348", "www.grossisten.example"))]
    rows = staged("companies", mapping, table)
    planner = run(rows, companies=index_companies(by_org, by_domain))
    plan = planner.plans[rows[0].id]
    assert plan.action is None
    (blocked,) = plan.issues
    assert (blocked["code"], blocked["severity"]) == ("ambiguous_match", "error")
    assert {c["id"] for c in blocked["params"]["candidates"]} == {str(by_org.id), str(by_domain.id)}

    # "Uppdatera befintlig…" picks one; the choice survives the next run.
    rows = staged("companies", mapping, table)
    rows[0].override_action, rows[0].override_record = "update", by_domain.id
    picked = run(
        rows, companies=index_companies(by_org, by_domain), overrides={by_domain.id: by_domain}
    )
    plan = picked.plans[rows[0].id]
    assert (plan.action, plan.record_id, plan.reason) == ("update", by_domain.id, "user")
    assert plan.issues == []


def test_the_same_domain_with_another_org_number_is_weak() -> None:
    norr = company("Testbygg i Norr AB", org="4555024688", domain="testbygg-norr.example")
    mapping = {
        "version": 1,
        "columns": {
            "c0": {"entity": "company", "field": "name"},
            "c1": {"entity": "company", "field": "org_number"},
            "c2": {"entity": "company", "field": "website_url"},
        },
    }
    rows = staged(
        "companies",
        mapping,
        [(2, cells("Testbygg i Norr Fastigheter AB", "455502-4704", "testbygg-norr.example"))],
    )
    plan = run(rows, companies=index_companies(norr)).plans[rows[0].id]
    assert plan.action == "create"
    assert [(i["code"], i["params"]["record_id"]) for i in plan.issues] == [
        ("possible_duplicate", str(norr.id))
    ]


def test_overrides_are_kept() -> None:
    live = person("Åsa Öberg")
    people = PersonIndex(by_email={"asa.oberg@grossisten.example": live})
    rows = staged(
        "contacts", CONTACTS, [(2, cells("Åsa", "Öberg", "asa.oberg@grossisten.example"))]
    )
    rows[0].override_action = "skip"
    plan = run(rows, people=people).plans[rows[0].id]
    assert (plan.action, plan.reason, plan.record_id) == ("skip", "user", None)


# --- linking -----------------------------------------------------------------------------


def test_contacts_link_to_existing_companies_by_domain_then_name() -> None:
    grossisten = company("Exempel Grossisten AB", domain="grossisten.example")
    transporter = company("Påhittade Transporter AB")
    companies = index_companies(grossisten, names={"pahittade transporter": [transporter]})
    rows = staged(
        "contacts",
        CONTACTS,
        [
            (2, cells("Åsa", "Öberg", "asa.oberg@grossisten.example", "Exempel Grossisten AB")),
            (3, cells("Märta", "Ängström", "marta" + FREE_MAIL, "Påhittade Transporter AB")),
        ],
    )
    planner = run(rows, companies=companies)
    by_domain, by_name = planner.plans[rows[0].id], planner.plans[rows[1].id]
    assert by_domain.links == {"company_id": str(grossisten.id)} and by_domain.issues == []
    assert by_name.links == {"company_id": str(transporter.id)}
    assert codes(planner, rows[1]) == ["linked_by_name"]


def test_unknown_companies_become_one_stub_or_a_warning() -> None:
    table = [
        (2, cells("Lisa", "Holm", "lisa@okant.example", "Okänt Företag AB")),
        (3, cells("Omar", "Ali", "omar" + FREE_MAIL, "Okänt företag aktiebolag")),
        (4, cells("Ida", "Berg", "ida" + FREE_MAIL, "")),
    ]
    rows = staged("contacts", CONTACTS, table)
    planner = run(rows)
    (stub,) = planner.stubs.values()
    assert stub.values == {"name": "Okänt Företag AB", "website_url": "okant.example"}
    assert planner.plans[rows[0].id].links == {"company_group_key": stub.group_key}
    assert planner.plans[rows[1].id].links == {"company_group_key": stub.group_key}
    assert planner.plans[rows[2].id].links == {}

    rows = staged("contacts", CONTACTS, table)
    planner = run(rows, options=Options(create_missing_companies=False))
    assert planner.stubs == {}
    (warning,) = planner.plans[rows[0].id].issues
    assert warning["code"] == "company_not_found"
    assert warning["params"] == {"name": "Okänt Företag AB"}
    assert codes(planner, rows[2]) == []


def test_contacts_link_to_companies_of_another_source() -> None:
    companies_mapping = {
        "version": 1,
        "columns": {
            "c0": {"entity": "company", "field": "name"},
            "c1": {"entity": "company", "field": "website_url"},
        },
    }
    first = staged(
        "companies",
        companies_mapping,
        [
            (2, cells("Exempel Grossisten AB", "www.grossisten.example")),
            (3, cells("Påhittade Transporter AB", "")),
        ],
        file_name="kunder.csv",
    )
    second = staged(
        "contacts",
        CONTACTS,
        [
            (2, cells("Åsa", "Öberg", "asa.oberg@grossisten.example", "Exempel Grossisten AB")),
            (3, cells("Märta", "Ängström", "marta" + FREE_MAIL, "Påhittade Transporter")),
        ],
        position=1,
        file_name="kontakter.csv",
    )
    planner = run(first + second)
    assert planner.plans[second[0].id].links == {"company_group_key": first[0].group_key}
    assert planner.plans[second[0].id].issues == []
    assert planner.plans[second[1].id].links == {"company_group_key": first[1].group_key}
    assert codes(planner, second[1]) == ["linked_by_name"]


def test_deals_link_to_their_rows_company_and_contact() -> None:
    mapping = {
        "version": 1,
        "columns": {
            "c0": {"entity": "deal", "field": "name"},
            "c1": {"entity": "company", "field": "name"},
            "c2": {"entity": "contact", "field": "email"},
        },
    }
    rows = staged(
        "deals_with_company_contact",
        mapping,
        [(2, cells("Sponsring 2025", "Exempel Grossisten AB", "asa.oberg@grossisten.example"))],
    )
    planner = run(rows)
    deal = find(rows, 2, "deal")
    assert planner.plans[deal.id].links == {
        "company_group_key": deal.group_key,
        "contact_group_key": deal.group_key,
    }
    assert planner.plans[deal.id].action == "create"


def test_lookups_name_every_key_once() -> None:
    rows = dubbletter_rows()
    wanted = Planner(rows, Options()).lookups()
    assert "4321012348" in wanted.org_numbers and "4555024688" in wanted.org_numbers
    assert {"grossisten.example", "testbygg-norr.example"} <= wanted.domains
    assert "asa.oberg@grossisten.example" in wanted.emails
    counts: defaultdict[str, int] = defaultdict(int)
    for email in wanted.emails:
        counts[email] += 1
    assert max(counts.values()) == 1


def test_ten_thousand_rows_plan_quickly() -> None:
    """10 000 source rows (20 000 staged rows), every tenth a duplicate of an earlier one."""
    import time

    table = []
    for n in range(10_000):
        k = n - 1 if n % 10 == 9 else n
        table.append(
            (
                n + 2,
                cells(f"Bolag {k} AB", "", "Anna", f"Test{k}", f"anna.test{k}@bolag{k}.example"),
            )
        )
    rows = staged("contacts_with_company", CONTACTS_WITH_COMPANY, table)
    started = time.perf_counter()
    planner = run(rows)
    elapsed = time.perf_counter() - started
    skipped = sum(1 for plan in planner.plans.values() if plan.reason == "in_batch")
    assert skipped == 2_000
    assert elapsed < 10, f"{elapsed:.1f} s"


# --- several files in one batch ----------------------------------------------------------

KUNDER = {
    "version": 1,
    "columns": {
        "c0": {"entity": "company", "field": "name"},
        "c1": {"entity": "company", "field": "org_number"},
        "c2": {"entity": "company", "field": "address_line1"},
        "c3": {"entity": "company", "field": "postal_code"},
        "c4": {"entity": "company", "field": "city"},
        "c7": {"entity": "company", "field": "website_url"},
    },
}
KONTAKTER = {
    "version": 1,
    "columns": {
        "c0": {"entity": "contact", "field": "first_name"},
        "c1": {"entity": "contact", "field": "last_name"},
        "c2": {"entity": "contact", "field": "email"},
        "c4": {"entity": "contact", "field": "company_name"},
        "c5": {"entity": "contact", "field": "job_title"},
    },
}


def kunder_and_kontakter() -> tuple[list[Row], list[Row]]:
    text = (FIXTURES / "kunder_semikolon_win1252.csv").read_text(encoding="cp1252")
    lines = list(csv.reader(text.splitlines()[1:], delimiter=";"))  # after "sep=;"
    kunder = staged(
        "companies",
        KUNDER,
        [(n, cells(*values)) for n, values in enumerate(lines[1:], start=3)],
        file_name="kunder_semikolon_win1252.csv",
    )
    with (FIXTURES / "kontakter_utf8_bom.csv").open(encoding="utf-8-sig", newline="") as f:
        table = list(csv.reader(f))
    kontakter = staged(
        "contacts",
        KONTAKTER,
        [(n, cells(*values)) for n, values in enumerate(table[1:], start=2)],
        position=1,
        file_name="kontakter_utf8_bom.csv",
    )
    return kunder, kontakter


def test_contacts_of_one_file_link_to_companies_of_another() -> None:
    kunder, kontakter = kunder_and_kontakter()
    planner = run(kunder + kontakter)
    by_name = {row.values["name"]: row for row in kunder}
    for contact in kontakter:
        plan = planner.plans[contact.id]
        company = by_name[contact.values["company_name"]]
        assert plan.links == {"company_group_key": company.group_key}, contact.number
        assert plan.action == "create"
    # Lena's address is on another domain: the link is by name only.
    lena = next(row for row in kontakter if row.values["first_name"] == "Lena")
    assert codes(planner, lena) == ["linked_by_name"]
    others = [row for row in kontakter if row is not lena]
    assert all(codes(planner, row) == [] for row in others)
    assert planner.stubs == {}


def sponsor_workbook() -> list[Row]:
    """Both visible sheets of `sponsorer_partnerorg.xlsx` as the browser stages them
    (scripts/fixtures/build_import_fixtures.py): "Sponsorer 2025" with the 12-digit
    org.nr and a contact per sponsor, "Kontakter" with contacts by company name."""
    sponsors = staged(
        "contacts_with_company",
        {
            "version": 1,
            "columns": {
                "c0": {"entity": "company", "field": "name"},
                "c1": {"entity": "company", "field": "org_number"},
                "c3": {"entity": "company", "field": "city"},
                "c8": {"entity": "contact", "field": "full_name"},
                "c10": {"entity": "contact", "field": "email"},
            },
        },
        [
            (
                5,
                cells("Exempel Grossisten AB", "164321012348", "", "Örebro")
                | {"c8": "Åsa Öberg", "c10": "asa@grossisten.example"},
            ),
            (
                6,
                cells("Testbygg i Norr AB", "164555024688", "", "Luleå")
                | {"c8": "Björn Nyström", "c10": "bjorn@testbygg-norr.example"},
            ),
            (
                7,
                cells("Påhittade Transporter AB", "164677123459", "", "Malmö")
                | {"c8": "Märta Ängström", "c10": "marta@pahittade-transporter.example"},
            ),
        ],
        position=2,
        file_name="sponsorer_partnerorg.xlsx",
        sheet="Sponsorer 2025",
    )
    contacts = staged(
        "contacts",
        {
            "version": 1,
            "columns": {
                "c0": {"entity": "contact", "field": "first_name"},
                "c1": {"entity": "contact", "field": "last_name"},
                "c2": {"entity": "contact", "field": "company_name"},
                "c3": {"entity": "contact", "field": "email"},
            },
        },
        [
            (2, cells("Åsa", "Öberg", "Exempel Grossisten AB", "asa.oberg@grossisten.example")),
            (3, cells("Per", "Ström", "Exempel Grossisten AB", "per.strom@grossisten.example")),
            (
                4,
                cells(
                    "Märta",
                    "Ängström",
                    "Påhittade Transporter AB",
                    "marta.angstrom@pahittade-transporter.example",
                ),
            ),
        ],
        position=3,
        file_name="sponsorer_partnerorg.xlsx",
        sheet="Kontakter",
    )
    return sponsors + contacts


def test_the_sponsor_workbook_and_the_customer_file_make_one_company_per_org_number() -> None:
    kunder, kontakter = kunder_and_kontakter()
    workbook = sponsor_workbook()
    planner = run(kunder + kontakter + workbook)
    grossisten = next(r for r in kunder if r.values["name"] == "Exempel Grossisten AB")
    sponsor = find([r for r in workbook if r.sheet_name == "Sponsorer 2025"], 5, "company")
    plan = planner.plans[sponsor.id]
    assert (plan.action, plan.reason, plan.record_id) == ("skip", "in_batch", grossisten.id)
    assert next(i for i in plan.issues if i["code"] == "in_batch_duplicate")["params"] == {
        "row": grossisten.number,
        "file": "kunder_semikolon_win1252.csv",
        "sheet": None,
    }
    # The "Kontakter" sheet links to the companies, whichever row of the group is primary.
    sheet = [r for r in workbook if r.sheet_name == "Kontakter"]
    for row in sheet:
        if planner.plans[row.id].reason == "in_batch":
            continue  # its primary carries the link
        assert planner.plans[row.id].links["company_group_key"] in {r.group_key for r in kunder}, (
            row.number
        )
        assert "linked_by_name" not in codes(planner, row)
    # Åsa of the customer contacts and of the sponsor sheet's contact sheet are one person.
    asa_again = find(sheet, 2, "contact")
    assert planner.plans[asa_again.id].reason == "in_batch"
