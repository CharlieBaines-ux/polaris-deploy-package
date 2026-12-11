"""Chief-level roles (job title "Chief ...") can be left out of the people lists, dashboard and cost reports for now.

Switch off with SWP_HIDE_CHIEF_ROLES=false. Only listings and aggregates are filtered; a record is still reachable by its ID.
"""
import sqlalchemy as sa

from app.core.config import get_settings
from app.models import EmployeeAssignment

CHIEF_TITLE_PREFIX = "Chief "


def not_chief():
    """SQL condition on the joined as-at assignment: true for everyone except chief-level roles (when hiding is on)."""
    if not get_settings().hide_chief_roles:
        return sa.true()
    return sa.or_(EmployeeAssignment.job_title.is_(None), ~EmployeeAssignment.job_title.startswith(CHIEF_TITLE_PREFIX))
