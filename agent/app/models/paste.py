"""Contract 1.13: the stateless visa paste route. The text is never stored, cached or logged.
Contract 1.14 adds the entry-rule paste (`PasteEntryRequest`, `PasteEntryResult`)."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints

MAX_PASTE_CHARS = 20_000
_Iso2 = Annotated[str, StringConstraints(pattern=r"^[A-Za-z]{2}$")]


class PasteVisaRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    residence: _Iso2
    destination: _Iso2
    source_url: Annotated[str, StringConstraints(min_length=1, max_length=500)]
    text: Annotated[str, StringConstraints(min_length=1, max_length=MAX_PASTE_CHARS)]


class PasteVisaResult(BaseModel):
    """What the pasted text says, for this one response. No links: `source_host` is a host name shown as text."""

    status: Literal["OK", "REJECTED"]
    reason: str | None = None
    channel: str | None = None
    providers: list[str] = []
    quote: str | None = None
    source_host: str | None = None
    residence_matched: bool = False
    comparison: str | None = None


class PasteEntryRequest(BaseModel):
    """Contract 1.14: official page text a person pasted for the ENTRY RULE of one nationality. Never logged or stored."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    nationality: _Iso2
    source_url: Annotated[str, StringConstraints(min_length=1, max_length=500)]
    text: Annotated[str, StringConstraints(min_length=1, max_length=MAX_PASTE_CHARS)]


class PasteEntryResult(BaseModel):
    """Contract 1.14. `missing` holds `PasteMissing` values; `comparison` is CONFIRMED_ROW_KEPT, NO_CONFLICT,
    REPLACED_DRAFT or NO_ROW. No links: `source_host` is a host name shown as text."""

    status: Literal["APPLIED", "NEEDS_MORE", "REJECTED"]
    reason: str | None = None
    missing: list[str] = []
    entry: str | None = None
    max_stay_days: int | None = None
    quote: str | None = None
    source_host: str | None = None
    comparison: str | None = None
