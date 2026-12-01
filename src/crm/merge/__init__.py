"""Merging companies and contacts with undo (#62): the relation registry, the merge and
the undo services. See crm.merge.service and crm.merge.unmerge."""

from crm.merge import registry, service, unmerge

__all__ = ["registry", "service", "unmerge"]
