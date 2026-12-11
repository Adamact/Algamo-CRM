"""In-app notifications (#96): badges, a notification list and a morning summary inside the
CRM. The CRM never sends email (R1), and nothing here sends email, SMS or push either.

Importing the package registers the two entities (crm.notifications.types) and the
event-driven producers (crm.notifications.producers); the date-based ones are made by the
worker job crm.worker.jobs.notifications (crm.notifications.daily).
"""

from crm.notifications import producers, types

__all__ = ["producers", "types"]
