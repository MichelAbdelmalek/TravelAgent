"""One visa deadline function (A7.7d). Pure. The checklist timeline and the lead-time warning both read it.

    submit_by    = start - (extended or normal decision time) - 7 days
    book_by      = submit_by - appointment lead days (VISA_APPOINTMENT_LEAD_DAYS, default 21)
    insurance_by = book_by

These are planning margins, not legal rules. The legal "latest application date" is a separate, labelled line.
When no decision time is known the planning default is 45 days (the longest decision time of the Schengen Visa Code).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

SUBMIT_BUFFER_DAYS = 7
DEFAULT_DECISION_DAYS = 45
DEFAULT_LEAD_DAYS = 21


@dataclass(frozen=True)
class VisaDeadlines:
    submit_by: date
    book_by: date
    insurance_by: date
    decision_days_used: int
    lead_days: int
    book_by_passed: bool  # the recommended booking date is already in the past


def compute(
    start: date,
    decision_days: int | None,
    extended_days: int | None,
    today: date,
    settings: Any | None = None,
    *,
    lead_days: int | None = None,
) -> VisaDeadlines:
    lead = lead_days if lead_days is not None else int(getattr(settings, "visa_appointment_lead_days", DEFAULT_LEAD_DAYS))
    used = extended_days or decision_days or DEFAULT_DECISION_DAYS
    submit_by = start - timedelta(days=used + SUBMIT_BUFFER_DAYS)
    book_by = submit_by - timedelta(days=lead)
    return VisaDeadlines(submit_by, book_by, book_by, used, lead, book_by < today)
