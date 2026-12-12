"""Fixtures shared across the FUP suites (#100): the isolation suite's `iso` and
`client_as`, and the mocked Graph mailbox world of the draft tests (#94)."""

from integration.follow_ups.test_drafts import db, mailbox, make_app, world
from integration.isolation.conftest import client_as, iso

__all__ = ["client_as", "db", "iso", "mailbox", "make_app", "world"]
