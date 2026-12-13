"""Google: the scope policy (#124, docs/adr/0004-gmail-scopes.md) and the Gmail compose window.

The only package under src/ that may ever call the Gmail API (`gmail.googleapis.com`), and
then only for the metadata reads of #125; the `r1-gmail-api` guardrail fails such a call
anywhere else. Nothing here, or anywhere, may send (R1): the send endpoints are refused
everywhere, this package included.
"""
