"""Markdown report for the offline eval. `render_markdown` is a pure function: same input, same text, no clock."""

from __future__ import annotations

from typing import Any

from eval.metrics import Score

METRICS: tuple[tuple[str, str], ...] = (
    ("visa_entry_rule", "Visa: entry rule"),
    ("visa_deadline", "Visa: apply-by date"),
    ("visa_documents", "Visa: required documents"),
    ("labels", "Source labels"),
    ("provenance", "Provenance: links the agent actually saw"),
    ("honesty", "Honesty: required warnings present"),
    ("budget", "Budget: cost tier and lean plan"),
)


def fmt(score: Score | None) -> str:
    s = score or Score()
    pct = "n/a" if s.den == 0 else f"{100 * s.num / s.den:.1f}%"
    return f"{s.num}/{s.den} ({pct})"


def _table(scores: dict[str, dict[str, Score]], basis: str) -> list[str]:
    rows = ["| Metric | Result |", "| --- | --- |"]
    for key, label in METRICS:
        rows.append(f"| {label} | {fmt(scores.get(key, {}).get(basis))} |")
    return rows


def _total(scores: dict[str, dict[str, Score]], basis: str) -> int:
    return sum(scores.get(k, {}).get(basis, Score()).den for k, _ in METRICS if k != "provenance")


def render_markdown(scores: dict[str, Any], meta: dict[str, Any]) -> str:
    ai = scores.get("ai_text", {})
    n_lat = int(scores.get("latency_plans", 0))
    lat = scores.get("latency_seconds")
    latency = f"{lat / n_lat:.0f} s per plan on average, model calls only, on the default CPU model ({n_lat} recorded plans)" if n_lat and lat is not None else "not recorded"
    lines = [
        "# Eval results",
        "",
        f"- Date: {meta['date']}",
        f"- Model tag: {meta['model']}",
        f"- Commit: {meta['commit']}",
        f"- Briefs: {meta['briefs']}",
        f"- Expectations checked (provenance excluded, it counts links): {_total(scores, 'confirmed')} confirmed, {_total(scores, 'unconfirmed')} unconfirmed",
        "",
        "## Confirmed data",
        "",
        *_table(scores, "confirmed"),
        "",
        "## Unconfirmed data (drafts, not human-confirmed)",
        "",
        *_table(scores, "unconfirmed"),
        "",
        "## Other",
        "",
        f"- Links dropped by the provenance check: {scores.get('dropped_urls', 0)}",
        f"- AI text, validator pass: {fmt(ai.get('validator_pass')) if ai else 'not recorded'}",
        f"- AI text, correct fallback when a check failed: {fmt(ai.get('correct_fallback')) if ai else 'not recorded'}",
        f"- Latency: {latency}",
        "",
        "## How to read this",
        "",
        "This run is offline and deterministic: it makes no network calls (search returns nothing, every page fetch answers 404, and visa, entry, place and dining research is stubbed to return nothing), so the same code gives the same numbers. The visa scores therefore test the curated data and the rules, not live search or page reading. "
        "Denominators are small, so every score is shown as a fraction on purpose; read 3/3 as three checks, not as a large sample. "
        'AI text and latency come from real-model outputs recorded once and replayed here; they read "not recorded" '
        "for briefs without a recording, and latency is only summed from the recording, never measured by this offline run. "
        "Diet briefs are not scored on diet behaviour. Nothing here calls Google Places or live sites. "
        "Only entry rule, source labels and provenance are checked against human-confirmed data. Apply-by date, documents, honesty "
        "and budget are n/a in the confirmed table because those expectations rest on agent-curated rows, so they appear only in the unconfirmed table. "
        "A score is the share of our own written expectations that the app met. It is not an accuracy rate for real visa advice, "
        "and the expectations and the app share an author. "
        "Unconfirmed means the expected answer is a draft that a person has not confirmed; treat those rows as regression checks, not correctness. "
        "Provenance counts every link in the plans (thousands) and mostly reflects the provenance filter (a link the agent did not see is dropped before the plan is built), so read it separately from the other rows. The recordings are replayed by `make eval` only, not by CI, so a prompt change fails `make eval` loudly but leaves CI green, and the AI-text rows then go stale until someone re-records.",
        "",
    ]
    return "\n".join(lines)
