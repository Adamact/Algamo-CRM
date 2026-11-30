"""Own authentication: argon2 passwords, server-side sessions, the access gate.

Microsoft sign-in (#7) and invitations (#24) plug into the same session service
(`sessions.create_session`). The CRM never sends email (R1): new users arrive through
the CLI or copyable invite links.
"""
