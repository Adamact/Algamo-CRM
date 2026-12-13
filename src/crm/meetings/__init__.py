"""Möten (#127): read-only calendar metadata from Microsoft 365, matched to contacts.

`graph.py` reads calendarView delta, `sync.py` stores what each organization may keep,
`records.py` reads meetings for records (timeline and "Kommande möten"), `service.py`
configures and disconnects. Nothing here ever writes to a calendar (R1). The working-day
calendar for date pickers is crm.calendar (#86), a different thing.
"""
