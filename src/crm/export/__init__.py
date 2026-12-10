"""Exports (#64): a list view as Excel or CSV, and the whole organization as a zip.

Nothing is stored on the server: files are built in memory or streamed straight into
the response, never into temporary files (and `X-Accel-Buffering: no` keeps a proxy from
buffering them to disk).
"""
