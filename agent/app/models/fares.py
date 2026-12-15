"""Contract 1.18: the fare book-link route (additive). The request carries no traveller data."""

from __future__ import annotations

import datetime as dt

from pydantic import BaseModel, ConfigDict


class FareBookLinkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FareBookLink(BaseModel):
    url: str
    expires_at: dt.datetime | None = None
