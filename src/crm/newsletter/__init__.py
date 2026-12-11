"""Newsletter consent, the marketing suppression list and the audience predicate (#138).

The data foundation of "Utskick & nyhetsbrev": who agreed to the newsletter (with proof),
who said no (never again in bulk), and who may therefore be in an audience. Nothing here
sends anything (R1); the ESP sync (#141) and batch drafts (#144) read it.

- crm.newsletter.consent: record, confirm, withdraw and suppress;
- crm.newsletter.eligibility: `is_suppressed`, `newsletter_audience_sql`,
  `batch_draft_skip_reason`, the single source of truth for later issues;
- crm.newsletter.settings: the admin setting `store_consent_ip`;
- crm.newsletter.entities: importing the package registers the `marketing_consent`
  entity, the contact's timeline items and the merge relation.
"""

from crm.newsletter import entities, settings

__all__ = ["entities", "settings"]
