# Guardrail samples

Passing and failing inputs for each rule in `scripts/guardrails/`, used by
`tests/unit/test_guardrails.py`. The scanner never scans this folder: the failing samples
violate the hard rules on purpose. Everything here is fictional.

The `*.xlsx.sample` files are small workbooks (zip archives) for the spreadsheet rule (#52), with
one email address in cell A2.
