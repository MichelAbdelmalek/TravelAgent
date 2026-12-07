# Task 5 reading list: official country lists to read and confirm

I (the agent) have **not opened these links**: the organization's browser policy and the sites' own rules block automated reading. The addresses come from the repo's data files and my knowledge; if one has moved, search the same site for the page named in "Find". Each address is on the app's official-domain allowlist, so `make curate-list` accepts it as `--url`.

How to use one list: open the page in your browser, copy the list text, then run (the text goes in on stdin, nothing is written to disk):

```bash
make curate-list CURATE_ARGS="--url <address> --destination <SCHENGEN|ISO2> --requirement <VISA_REQUIRED|VISA_FREE|EVISA|ETA_REQUIRED> --label '<name of the list>'" < list.txt
```

Read the printed row and every `# UNMATCHED:` line, then put it in `agent/app/data/visa_requirements.yaml` with `checked_by: person`, `confidence: HIGH`, your own `note` (conditions, version date), regenerate the `CHECKSUMS` line and run `make check-visa-kb`.

## 1. Schengen (do this first: it covers 29 destinations and every nationality)

| Read | Address | Find |
|---|---|---|
| Regulation (EU) 2018/1806, consolidated version | https://eur-lex.europa.eu/eli/reg/2018/1806/oj | On the EUR-Lex page open the "Consolidated versions" or "Document information" tab and take the latest consolidated text. The shipped rows cite the ORIGINAL 2018 text; later amendments moved countries. |
| Annex I (visa required) | same document | `--destination SCHENGEN --requirement VISA_REQUIRED --label "Annex I"` |
| Annex II (visa exempt, 90 days in 180) | same document | `--destination SCHENGEN --requirement VISA_FREE --max-stay-days 90 --label "Annex II"`; copy the conditions (biometric passport, special territories) into the note |
| Cross-check, optional | https://home-affairs.ec.europa.eu/policies/schengen/visa-policy_en | the European Commission's own visa policy pages (the exact list page may have moved) |

Then replace `req.lb.schengen`, `req.eg.schengen`, `req.us.schengen` by the two list rows (their answers are inside the lists). The KB rule fails if the old rows and the new rows disagree. ETIAS (not yet in force) is H9b: write it in the note only if the page you read says so.

## 2. Other destinations (one commit each; stop where no country list is published)

| Destination | Address | Find |
|---|---|---|
| GB (`--destination GB`) | https://www.gov.uk/guidance/immigration-rules/immigration-rules-appendix-visitor-visa-national-list | the visa national list: `VISA_REQUIRED` |
| GB, electronic travel authorisation | https://www.gov.uk/guidance/get-an-electronic-travel-authorisation-eta | the list of countries whose nationals need an ETA: `ETA_REQUIRED` |
| US (`--destination US`) | https://travel.state.gov/content/travel/en/us-visas/tourism-visitor/visa-waiver-program.html | Visa Waiver Program countries (they need ESTA: `ETA_REQUIRED`); every other nationality needs a visa, but that "everyone else" rule is NOT a list: leave it out, those stay "not verified" |
| CA (`--destination CA`) | https://www.canada.ca/en/immigration-refugees-citizenship/services/visit-canada/eta/eligibility.html | eTA-eligible countries (`ETA_REQUIRED`) |
| CA, country entry requirements | https://www.canada.ca/en/immigration-refugees-citizenship/services/visit-canada/entry-requirements-country.html | per-country page; no single list, so only if a list is shown |
| JP (`--destination JP`) | https://www.mofa.go.jp/j_info/visit/visa/short/novisa.html | countries exempt from the short-stay visa (`VISA_FREE`, copy the allowed days per country into the note) |
| TR (`--destination TR`) | https://www.evisa.gov.tr/en/info/ | countries eligible for the e-Visa (`EVISA`) |
| IN (`--destination IN`) | https://indianvisaonline.gov.in/evisa/tvoa.html | countries eligible for the e-Visa (`EVISA`) |
| AU | https://immi.homeaffairs.gov.au/ (search "eVisitor 651" and "Electronic Travel Authority 601") | eligibility is per visa subclass, not one list: confirm only if a clean country list is shown |

## 3. Not a country list, so not in this task

- Application centres (one row per residence and destination), document checklists, fees and processing times: still pair by pair with `make curate-visa`.
- EU/EEA/Swiss nationals travelling inside Schengen: there is no rule for this in the data (a French citizen to Germany is "not confirmed"). It needs its own sourced rule; tell me and I will plan it.
