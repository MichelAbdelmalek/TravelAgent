# Recompute after a pasted entry rule: short design

Spec for the plan `docs/superpowers/plans/2026-12-10-recompute-after-paste.md`. Approved by the user on 2026-12-10 ("Option a, do the timeline in full").

**Why.** After a paste the visa section is rebuilt, but the dated checklist items, the lead-time warning and the budget still reflect the old answer. Only an INFO notice says so. A person who pastes "no visa needed" should not keep a "book the visa appointment by ..." item, and one who pastes "visa needed" should get the dates.

**Goals.** (1) Timeline: after a paste, the visa-dated checklist items, the passport and insurance items that depend on the visa date, and the `VISA_LEAD_TIME` warning are recomputed from the rebuilt visa section with the same pure functions the first build uses. (2) Budget (option a): when the rebuilt section has no traveller who needs a visa fee, the "Visa fees" line leaves the budget and the totals, difference, status and share are recomputed; nothing is invented when a visa is now needed and no fee is known.

**Non-goals.** No rerun of the budget step (no FX lookup, nothing async). No fee from a paste. No change to the AI-written overview, the itinerary or other sections. No contract change.

**Constraints.** Offline and deterministic. No pasted text or address in logs. A confirmed row still wins (nothing to recompute when it kept its answer: the rebuilt section is the same).

**Approaches.** (a) Recompute the timeline fully and only drop the fee line in the budget (chosen). (b) Rerun the whole budget step: exact, but needs the exchange-rate lookup and may move other lines. (c) Only reword the notice: what we have today.

**Calls I made.** The AI-written timeline is not kept after a job finishes, so every VISA-category item, the "Check passport validity now" item and the "Buy travel insurance" item are replaced by the deterministic ones (an AI-written item of the same family is replaced too). When the fee line goes, the lean plan and the fit explanation are cleared (they quote the old totals); the savings tips are cleared only when the status leaves OVER. The notice wording stops saying the dates and budget are stale and keeps the overview.
