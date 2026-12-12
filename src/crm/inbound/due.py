"""When a website lead must be answered (#123): by the end of the next working day.

The website promises a reply within one working day, so a request submitted on any day,
working or not, is due on the first working day after the day it was submitted, in the
organization's time zone and calendar (weekends, Swedish holidays, the aftnar the
organization does not work, its own closed days; #85).

    Thursday 2027-12-23 14:00 -> Monday 2027-12-27 (Julafton, then the weekend)
    Thursday 2027-06-24       -> Monday 2027-06-28 (Midsommarafton, then the weekend)
"""

from datetime import date, datetime

from crm.calendar.dates import to_org_local_date
from crm.calendar.working import WorkingCalendar


def reply_due_date(calendar: WorkingCalendar, timezone: str, submitted_at: datetime) -> date:
    return calendar.next_working_day(to_org_local_date(submitted_at, timezone))
