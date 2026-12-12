"""Registered seeders, in any order (the runner sorts them by `depends_on`).

A later epic adds a module here (e.g. `companies.py` with
`SEEDER = Seeder("companies", ("orgs_and_members",), run)`) and appends it to SEEDERS.
"""

from crm.seed.runner import Seeder
from crm.seed.seeders import (
    companies,
    deals,
    email_activity,
    email_templates,
    follow_ups,
    kunder_defaults,
    orgs_and_members,
    people,
    quotes,
    sponsorship,
    tasks,
    trash,
)

SEEDERS: tuple[Seeder, ...] = (
    orgs_and_members.SEEDER,
    kunder_defaults.SEEDER,
    companies.SEEDER,
    people.SEEDER,
    deals.SEEDER,
    email_templates.SEEDER,
    tasks.SEEDER,
    sponsorship.SEEDER,
    quotes.SEEDER,
    email_activity.SEEDER,
    trash.SEEDER,
    follow_ups.SEEDER,
)
