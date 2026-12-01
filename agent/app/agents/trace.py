"""RunTrace: what an agent run saw (provenance) and used."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.services.link_policy import Provenance, normalize_url


@dataclass
class RunTrace:
    seen_urls: Provenance = field(default_factory=Provenance)
    sources: dict[str, str] = field(default_factory=dict)  # normalized url -> title
    iterations: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    web_searches: int = 0
    web_fetches: int = 0
    tool_counts: dict[str, int] = field(default_factory=dict)  # successful calls per tool

    def add_url(self, url: str | None, title: str | None = None) -> None:
        norm = normalize_url(url)
        if norm:
            self.seen_urls.add(norm)
            if title and norm not in self.sources:
                self.sources[norm] = title[:200]
