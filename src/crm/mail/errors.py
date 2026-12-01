"""Errors of the mail module's R1 guards (#68)."""


class MailGuardError(Exception):
    """Something would let the CRM send email (R1)."""


class ForbiddenMailScopeError(MailGuardError):
    """A requested or granted scope can send email (or is a catch-all scope)."""


class ForbiddenMailOperationError(MailGuardError):
    """An HTTP request to a mail provider would send email."""
