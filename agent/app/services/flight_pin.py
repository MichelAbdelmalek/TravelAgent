"""Contract 1.21: a flight choice pinned by a re-plan. The pinned pick becomes the one flight section content
without any fare request. No orchestration imports."""

from __future__ import annotations

from app.models.sections import FlightChoice, FlightSection
from app.services.flight_figure import CHOSEN_LEAD, best_balance_pick_text

FLIGHT_CHOSEN = "FLIGHT_CHOSEN"
CHOSEN_SAME_DATES_TEXT = (
    "This plan uses the flight you chose on an earlier plan. Only the flight figure, the budget and the summary "
    "were recalculated, by fixed rules; the other tabs are unchanged."
)
CHOSEN_NEW_DATES_TEXT = (
    "This plan was made again for the dates of the flight you chose on an earlier plan. The fare is a cached price "
    "and may have changed; check it before you book."
)

__all__ = ["CHOSEN_LEAD", "CHOSEN_NEW_DATES_TEXT", "CHOSEN_SAME_DATES_TEXT", "FLIGHT_CHOSEN", "apply_pin", "pinned"]


def pinned(choice: FlightChoice) -> FlightChoice:
    """A copy of the choice as the re-plan keeps it: exact dates now, no rank reasons."""
    return choice.model_copy(update={"dates_differ": False, "rank_reasons": []}, deep=True)


def apply_pin(section: FlightSection, pin: FlightChoice, currency: str) -> None:
    """The pinned pick is the only choice and the chosen one; fare picks and the notice are cleared and the
    summary is the chosen lead (None-safe: an unusable pick keeps the old summary)."""
    section.fare_picks = []
    section.flight_choices = [pin]
    section.chosen_flight_id = pin.pick.id
    section.flight_notice = None
    text = best_balance_pick_text(section, currency)
    if text is not None:
        section.picks_summary = text
