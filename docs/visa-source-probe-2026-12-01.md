# Visa source probe, 2026-12-01 (task V3)

Tool: `scripts/probe_visa_sources.py` (`make probe-visa-sources`). Statuses and hashes only; no page text is stored here.

Politeness: User-Agent `TravelAgentBot/1.0 (+self-hosted trip planner)`, robots.txt checked first (fail closed), at least 2 s between requests to a host, 12 s timeout, SSRF guard on every hop, no retries, no workaround for any refusal. Provider (VFS, TLScontact, BLS) and commercial pages are never fetched.

| Source id | Host | Result | `fetch` | Hash |
|---|---|---|---|---|
| src.fr.ec_apply | home-affairs.ec.europa.eu | 200, readable, 40 items extracted | true | set |
| src.fr.ec_fee_news | home-affairs.ec.europa.eu | 200, readable, 28 items | true | set |
| src.fr.lb_demander | lb.diplomatie.gouv.fr | 200, readable, 28 items | true | set |
| src.fr.lb_home | lb.diplomatie.gouv.fr | 200, readable (notices) | false (link only) | none |
| src.fr.lb_advice | www.diplomatie.gouv.fr | 200, readable (notices) | false (link only) | none |
| src.fr.ec_news | home-affairs.ec.europa.eu | 200, readable (notices) | false (link only) | none |
| src.fr.france_visas | france-visas.gouv.fr | robots.txt answered 403: treated as disallowed, page not requested | false | none |
| src.fr.eurlex_visa_code | eur-lex.europa.eu | robots.txt not obtainable (blocked/challenge response): treated as disallowed, page not requested | false | none |
| src.fr.lb_tls | visas-fr.tlscontact.com | provider, never fetched | false | none |
| src.fr.lb_vfs | visa.vfsglobal.com | provider, never fetched | false | none |

Candidate `travel-europe.europa.eu` was removed after robots.txt could not be read.

Hashes were computed twice, a few seconds apart, and were identical. They use the runtime extractor's block hash (`app/tools/visa_extract.block_hash`) over the items under the profile's heading anchor. Refresh with `make probe-visa-sources PROBE_VISA_ARGS="--update-hashes"`; it rewrites `content_hash`, `hash_checked` and the CHECKSUMS line of `visa_sources.yaml`.

Not verified (left as drafts): France-Visas pages and the EUR-Lex legal text could not be read by an automated client, so every article reference (Art. 10-16, 23, 24, 32, Annex II) and the figures that rest on them (EUR 30,000 insurance, 59-month fingerprint reuse, under-12 fingerprint exemption, under-6 fee exemption, 10-year passport and 2 blank pages) need a maintainer with a browser.
