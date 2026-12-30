# Security audit findings

Branch `portfolio-readiness`, audit date 2026-12-27 (scans ran 2026-12-26/27). Phase 1 (sections 1 to 6) was read-only; the upgrades in "Applied upgrades" were applied afterwards and only OSV-Scanner was re-run (section 7). Tools used: OSV-Scanner v2.8.1, Trivy 0.77.0, gitleaks v8.30.1, pip-audit 2.7.3, OWASP Dependency-Check plugin 10.0.4 (did not complete). Raw scan output is kept outside the repo (scratchpad), not committed.

## 1. Tools, tags and database dates

| Tool | Image / version | Database | Status |
|---|---|---|---|
| OSV-Scanner | `ghcr.io/google/osv-scanner:v2.8.1` | OSV online API, queried 2026-12-27 | Ran on `web/pom.xml` (17 direct entries) and `agent/requirements.txt` (65 packages). Maven Central returned HTTP 429 during transitive resolution, so the Java tree may be incomplete (see 5). |
| Trivy fs | `aquasec/trivy:0.77.0` | vuln DB v2 updated 2026-12-26T19:10Z; Java DB v1 updated 2026-12-26T01:02Z | `agent/requirements.txt`: ran. `web/` (pom.xml): DID NOT RUN, Maven Central 429 (Retry-After 1750 s). |
| pip-audit | 2.7.3 via `make audit-py` | PyPI/OSV live | Ran (exit 1: vulnerabilities found). |
| OWASP Dependency-Check | plugin 10.0.4 via `mvn -Paudit verify` (`maven:3.9.11-eclipse-temurin-21`; run on a `git archive` copy under the scratchpad, `-DskipTests`) | NVD, no API key | NOT COMPLETED: time-boxed to 10 min. NVD download reached 20 % (90,000 of 454,251 records) and was stopped; no report produced. The container was removed. No NVD key added. |
| gitleaks | `zricethezav/gitleaks:v8.30.1` | built-in rules | Ran over full history (247 commits, all refs scanned via `git`), values redacted. |
| Trivy image | `aquasec/trivy:0.77.0` | as above | `python:3.12.8-slim-bookworm`, `eclipse-temurin:21.0.8_9-jre`, `searxng/searxng:2026.11.30-ac80ddb03`: ran. `maven:3.9.11-eclipse-temurin-21`: FAILED (post-analysis "context deadline exceeded" while the 975 MB Java DB downloaded; not retried). `ollama/ollama:0.9.6`: FAILED (Docker daemon "no space left on device" during image export; not retried to avoid filling the disk further). |

Not run: Trivy fs on `web/`, Dependency-Check results, Trivy image for maven and ollama. These are open items, not clean results.

## 2. Secrets and personal data

- `.env` is ignored: `.gitignore:2:.env`. `git log --all --oneline -- .env` returns nothing (never committed).
- `.env.example` header says all values are placeholders; secret-named keys checked (values not inspected beyond placeholder look): `AGENT_HMAC_SECRET`, `LLM_API_KEY` (a placeholder-style value), bcrypt password empty. No finding.
- gitleaks: 3 findings, all rule `generic-api-key`, all in test or planning text, values redacted and not recorded here. Checked by reading each location on 2026-12-27 (values not copied): all three are fixtures or false positives. Still not confirmed by a person; if you agree, add a `.gitleaksignore` entry.

| Rule | File | Commit | Line |
|---|---|---|---|
| generic-api-key | `agent/tests/test_places_client.py` | fc2c62f5 | 23 |
| generic-api-key | `agent/tests/test_fares_aviasales.py` | 217e641c | 410 |
| generic-api-key | `docs/superpowers/plans/2026-12-14-flight-fare-sources.md` | f94d78f8 | 784 |

Inspection result (my reading, not a person's confirmation):

| Location | Verdict |
|---|---|
| `agent/tests/test_places_client.py:23` (commit fc2c62f5) | Fixture: a test constant `KEY` for the Places client tests, value contains "test". |
| `agent/tests/test_fares_aviasales.py:410` (commit 217e641c) | Not a secret: an expected cache-key hash string in an assertion. |
| `docs/superpowers/plans/2026-12-14-flight-fare-sources.md:784` (commit f94d78f8) | Not a secret: a documentation step that names an environment flag (`..._ENABLED`) and `DUFFEL_TOKEN=` (empty); no token value. |

- Personal data (basic grep, tracked files and history): no real email addresses in committed files (only `user@evil.example`-style test strings). Git author metadata is one address (the owner's own, expected, not a finding). Low finding (FIXED, commit "docs: replace absolute local path with placeholder": replaced by `<repo>`): the absolute local path `/Users/<username>/Downloads/TravelAgent` appeared in `PLAN.md` (lines 5, 1823 to 1827) and `docs/process/PLAN_AMENDMENT_CYCLE7.md` (lines 15, 232) and reveals the local account name; consider redacting before publishing.

## 3. Dependency findings

Severity is the advisory's own rating (GitHub advisories via OSV). Reachability is from a grep of imports and config, "unknown" where not determined.

### 3.1 Python (agent), `agent/requirements.txt`: orjson 3.13.0 (transitive via langsmith and langgraph-sdk)

| Severity | Package | Version | Fixed version | IDs | Class |
|---|---|---|---|---|---|
| CRITICAL | orjson | 3.13.0 | none listed | GHSA-x24x-6cph-g679 / PYSEC-2026-4406 (Trivy CVE-2026-120506) | no-fix |
| HIGH | orjson | 3.13.0 | none listed | GHSA-8w9h-qcf8-jg86 (PYSEC-2026-4403), GHSA-gxwc-9pfr-x84p (PYSEC-2026-4404) | no-fix |
| MODERATE | orjson | 3.13.0 | none listed | GHSA-xx49-6mph-j9xm (PYSEC-2026-4405) | no-fix |

Tools agreeing: OSV-Scanner (8 ids = 4 GHSA + 4 PYSEC aliases), pip-audit (4 PYSEC), Trivy fs (1 critical, 2 high, 1 medium). Reachability: no direct `orjson` import in `agent/app`; present only as a dependency of `langsmith`/`langgraph-sdk` (used by `agent/app/orchestration/graph/build.py`, graph orchestrator, default is classic; `agent/app/telemetry_guard.py` disables tracing). Reachability of the vulnerable function: unknown. Action: no fixed release is published in the databases; check upstream for a newer orjson, and note that any bump must go through `make lock` and the 14-day release-age rule in `agent/lock-constraints.txt`.

### 3.2 Java (web), OSV-Scanner on `web/pom.xml` (Trivy and Dependency-Check did not produce Java results)

Unique advisories: 83 (CRITICAL 16, HIGH 28, MODERATE 29, LOW 10). Classes: 73 fixable by a patch or minor bump, 9 only fixed in a new major line (Spring Framework 7.0.x / Spring Security 7.0.x), 1 with no fix listed. Reachability applies to the whole web service: Spring MVC, Tomcat, Jackson (`AgentJson`, `PlanRequest`, `JsonExporter`), Spring Security (`SecurityConfig`), Thymeleaf templates, OWASP sanitizer (`HtmlSanitizerService`) are all in the request path (reachable in principle; exploitability per advisory: unknown). Actuator exposes only `health` (`application.yml`), which may reduce actuator advisories; unverified. `assertj-core` is test scope (not shipped).

Per-package detail (generated; "same-major" = fixed within the current major line, "major" = needs a new major):

```
## orjson 3.13.0
   ? PYSEC-2026-4403 - nofix
   ? PYSEC-2026-4404 - nofix
   ? PYSEC-2026-4405 - nofix
   ? PYSEC-2026-4406 - nofix
   CRITICAL GHSA-x24x-6cph-g679 - nofix
   HIGH GHSA-8w9h-qcf8-jg86 - nofix
   HIGH GHSA-gxwc-9pfr-x84p - nofix
   MODERATE GHSA-xx49-6mph-j9xm - nofix
## com.googlecode.owasp-java-html-sanitizer:owasp-java-html-sanitizer 20240325.1
   HIGH GHSA-g9gq-3pfx-2gw2 20260101.1 major
## ch.qos.logback:logback-core 1.5.18
   LOW GHSA-jhq6-gfmj-v8fx 1.5.34 same-major
   LOW GHSA-p47f-322f-whfh 1.5.33 same-major
   LOW GHSA-qqpg-mvqg-649v 1.5.25 same-major
   MODERATE GHSA-25qh-j22f-pwp8 1.5.19 same-major
   => same-major fix covers 4 of 4 : upgrade to 1.5.34
## com.fasterxml.jackson.core:jackson-core 2.19.2
   HIGH GHSA-7hhh-6rmp-j9qf 2.21.7 same-major
   HIGH GHSA-p6pp-m3f8-5c89 2.21.7 same-major
   HIGH GHSA-r7wm-3cxj-wff9 2.21.4 same-major
   MODERATE GHSA-72hv-8253-57qq 2.21.1 same-major
   => same-major fix covers 4 of 4 : upgrade to 2.21.7
## com.fasterxml.jackson.core:jackson-databind 2.19.2
   HIGH GHSA-cxp5-3px4-pw24 2.21.7 same-major
   HIGH GHSA-j3rv-43j4-c7qm 2.21.4 same-major
   HIGH GHSA-q4xh-88c3-wmh7 2.21.6 same-major
   HIGH GHSA-rmj7-2vxq-3g9f 2.21.4 same-major
   HIGH GHSA-wv8q-qhhj-9h54 2.21.7 same-major
   MODERATE GHSA-3pjw-73gf-8qr5 2.21.4 same-major
   MODERATE GHSA-5gvw-p9qm-jgwh 2.21.5 same-major
   MODERATE GHSA-5jmj-h7xm-6q6v 2.21.5 same-major
   MODERATE GHSA-gx83-3vf8-gh7j 2.21.6 same-major
   MODERATE GHSA-hgj6-7826-r7m5 2.21.4 same-major
   MODERATE GHSA-vvgp-rfg2-7rr6 2.21.5 same-major
   MODERATE GHSA-wjgm-6hv5-3cvf 2.21.6 same-major
   => same-major fix covers 12 of 12 : upgrade to 2.21.7
## io.micrometer:micrometer-core 1.15.4
   HIGH GHSA-g3pr-3p32-fp23 1.15.12 same-major
   HIGH GHSA-w737-wx49-qj23 1.15.12 same-major
   => same-major fix covers 2 of 2 : upgrade to 1.15.12
## org.apache.logging.log4j:log4j-api 2.24.3
   MODERATE GHSA-qv9r-c865-cp47 2.25.5 same-major
   => same-major fix covers 1 of 1 : upgrade to 2.25.5
## org.apache.tomcat.embed:tomcat-embed-core 10.1.46
   CRITICAL GHSA-5m62-pw8w-7w9f 10.1.55 same-major
   CRITICAL GHSA-9xv2-5v5q-p794 10.1.58 same-major
   CRITICAL GHSA-gcx9-497g-6cp6 10.1.58 same-major
   CRITICAL GHSA-h3x4-894j-xpx5 10.1.58 same-major
   CRITICAL GHSA-h6fc-48rj-7qqh 10.1.55 same-major
   CRITICAL GHSA-hjgg-fgrg-v37h 10.1.62 same-major
   CRITICAL GHSA-mqg3-r7h5-24x4 10.1.56 same-major
   CRITICAL GHSA-r29c-68gh-xp6x 10.1.55 same-major
   HIGH GHSA-563x-q5rq-57qp 10.1.52 same-major
   HIGH GHSA-5mp6-jrq3-r938 10.1.55 same-major
   HIGH GHSA-fv25-8xcx-gqjc 10.1.55 same-major
   HIGH GHSA-gx5v-xp9w-j4cg 10.1.55 same-major
   HIGH GHSA-h792-v28v-ppgr 10.1.56 same-major
   HIGH GHSA-mgp5-rv84-w37q 10.1.52 same-major
   HIGH GHSA-rv64-5gf8-9qq8 10.1.54 same-major
   HIGH GHSA-x4m4-345f-5h5g 10.1.54 same-major
   LOW GHSA-9m89-8frq-c98c 10.1.55 same-major
   LOW GHSA-hgrr-935x-pq79 10.1.47 same-major
   MODERATE GHSA-5v3h-fjv2-54fg 10.1.56 same-major
   MODERATE GHSA-9m3c-qcxr-9x87 10.1.53 same-major
   MODERATE GHSA-fpj8-gq4v-p354 10.1.50 same-major
   => same-major fix covers 21 of 21 : upgrade to 10.1.62
## org.assertj:assertj-core 3.27.4
   HIGH GHSA-rqfh-9r24-8c9r 3.27.7 same-major
   => same-major fix covers 1 of 1 : upgrade to 3.27.7
## org.springframework.boot:spring-boot 3.5.6
   HIGH GHSA-wwpq-f5c3-7hvx 3.5.14 same-major
   => same-major fix covers 1 of 1 : upgrade to 3.5.14
## org.springframework.boot:spring-boot-actuator-autoconfigure 3.5.6
   CRITICAL GHSA-qrf8-rpgm-gx6r - nofix
## org.springframework.boot:spring-boot-autoconfigure 3.5.6
   CRITICAL GHSA-qrf8-rpgm-gx6r - nofix
   MODERATE GHSA-ggg2-9786-hwc8 3.5.15 same-major
   => same-major fix covers 1 of 2 : upgrade to 3.5.15
## org.springframework.boot:spring-boot-starter-actuator 3.5.6
   HIGH GHSA-8hfc-fq58-r658 3.5.12 same-major
   HIGH GHSA-mgvc-8q2h-5pgc 3.5.12 same-major
   => same-major fix covers 2 of 2 : upgrade to 3.5.12
## org.springframework.security:spring-security-core 6.5.5
   LOW GHSA-vxf7-qj7q-83fh 6.5.10 same-major
   MODERATE GHSA-vj7f-9q44-g5xv 7.0.7 major
   MODERATE GHSA-x2wq-9x2f-fhj7 6.5.10 same-major
   => same-major fix covers 2 of 3 : upgrade to 6.5.10
## org.springframework.security:spring-security-web 6.5.5
   CRITICAL GHSA-mf92-479x-3373 6.5.9 same-major
   MODERATE GHSA-293q-567p-wmwq 6.5.11 same-major
   MODERATE GHSA-jvvm-h938-83p5 7.0.9 major
   MODERATE GHSA-vj7f-9q44-g5xv 7.0.7 major
   MODERATE GHSA-x2r2-rvhq-2mqv 6.5.11 same-major
   => same-major fix covers 3 of 5 : upgrade to 6.5.11
## org.springframework:spring-beans 6.2.11
   HIGH GHSA-96vf-qc2m-7q49 7.0.9 major
## org.springframework:spring-core 6.2.11
   LOW GHSA-659m-px2c-25wj 6.2.19 same-major
   => same-major fix covers 1 of 1 : upgrade to 6.2.19
## org.springframework:spring-expression 6.2.11
   HIGH GHSA-r5w3-xv2f-j59q 6.2.19 same-major
   LOW GHSA-9f52-rjqv-25qv 6.2.19 same-major
   MODERATE GHSA-wxpp-56q6-5pcg 6.2.19 same-major
   => same-major fix covers 3 of 3 : upgrade to 6.2.19
## org.springframework:spring-web 6.2.11
   HIGH GHSA-53cv-4frm-9p27 7.0.9 major
   MODERATE GHSA-549f-4rpc-3rw9 7.0.9 major
   MODERATE GHSA-7m2p-62gw-p8qq 6.2.19 same-major
   => same-major fix covers 1 of 3 : upgrade to 6.2.19
## org.springframework:spring-webmvc 6.2.11
   CRITICAL GHSA-cqhh-73qg-8434 7.0.9 major
   CRITICAL GHSA-j9f9-w8pj-32f8 7.0.9 major
   CRITICAL GHSA-pc63-qcmh-9cmg 7.0.9 major
   HIGH GHSA-3chg-m5w7-qfv5 6.2.19 same-major
   HIGH GHSA-x23c-287f-qqv5 6.2.19 same-major
   LOW GHSA-6hcq-hmm3-jj3c 6.2.17 same-major
   LOW GHSA-wg35-8jpf-2xv3 6.2.18 same-major
   MODERATE GHSA-4773-3jfm-qmx3 6.2.17 same-major
   MODERATE GHSA-6p4f-wcwh-5vvm 6.2.18 same-major
   MODERATE GHSA-72pg-x5f8-j25j 6.2.19 same-major
   MODERATE GHSA-957g-f97v-vppc 6.2.19 same-major
   MODERATE GHSA-cjpg-rgq5-fr37 6.2.19 same-major
   MODERATE GHSA-h3qp-gqrc-q736 6.2.19 same-major
   MODERATE GHSA-mq64-j8f9-9gcj 6.2.19 same-major
   => same-major fix covers 11 of 14 : upgrade to 6.2.19
## org.thymeleaf:thymeleaf 3.1.3.RELEASE
   CRITICAL GHSA-c9ph-gxww-7744 3.1.5.RELEASE same-major
   CRITICAL GHSA-r4v4-5mwr-2fwr 3.1.4.RELEASE same-major
   CRITICAL GHSA-xjw8-8c5c-9r79 3.1.4.RELEASE same-major
   => same-major fix covers 3 of 3 : upgrade to 3.1.5.RELEASE
## org.thymeleaf:thymeleaf-spring6 3.1.3.RELEASE
   CRITICAL GHSA-c9ph-gxww-7744 3.1.5.RELEASE same-major
   CRITICAL GHSA-r4v4-5mwr-2fwr 3.1.4.RELEASE same-major
   CRITICAL GHSA-xjw8-8c5c-9r79 3.1.4.RELEASE same-major
   => same-major fix covers 3 of 3 : upgrade to 3.1.5.RELEASE
```

#### Candidate patch/minor upgrades (same major line)

| Package | From | To | Type |
|---|---|---|---|
| spring-boot parent (and managed spring-boot*, actuator) | 3.5.6 | 3.5.16 (applied; the scan suggested 3.5.15) | patch |
| spring-framework (beans/core/expression/web/webmvc) | 6.2.11 | 6.2.19 | patch (managed by Boot) |
| spring-security (core, web) | 6.5.5 | 6.5.11 | patch (managed by Boot) |
| tomcat-embed-core | 10.1.46 | 10.1.62 | patch (managed by Boot) |
| jackson-core / jackson-databind | 2.19.2 | 2.21.7 | minor (needs BOM override; Boot 3.5 manages 2.19) |
| thymeleaf, thymeleaf-spring6 | 3.1.3.RELEASE | 3.1.5.RELEASE | patch |
| logback-core | 1.5.18 | 1.5.34 | patch |
| micrometer-core | 1.15.4 | 1.15.12 | patch |
| log4j-api | 2.24.3 | 2.25.5 | minor |
| assertj-core (test) | 3.27.4 | 3.27.7 | patch |
| owasp-java-html-sanitizer | 20240325.1 | 20260101.1 | date-versioned, treat as minor; verify API |

#### Major or no-fix

- Spring Framework 7.0.9: GHSA-cqhh-73qg-8434, GHSA-j9f9-w8pj-32f8, GHSA-pc63-qcmh-9cmg (spring-webmvc, CRITICAL), GHSA-96vf-qc2m-7q49 (spring-beans, HIGH), GHSA-53cv-4frm-9p27 and GHSA-549f-4rpc-3rw9 (spring-web): fixed only in 7.0.x, i.e. a Spring Boot 4 migration; major.
- Spring Security 7.0.7 / 7.0.9: GHSA-vj7f-9q44-g5xv, GHSA-jvvm-h938-83p5 (MODERATE): major.
- spring-boot-actuator-autoconfigure / spring-boot-autoconfigure GHSA-qrf8-rpgm-gx6r (CRITICAL): no fixed version listed for the 3.5 line in the OSV data; re-check after the Boot bump.

### 3.3 Container base images (Trivy image, OS packages)

**python:3.12.8-slim-bookworm** (CRITICAL/HIGH only; package, installed, fixed-in, count of CVEs)

| Package | Installed | Worst | Fixed in | CVEs |
|---|---|---|---|---|
| apt | 2.6.1 | HIGH | 2.6.2 | 1 |
| bsdutils | 1:2.38.1-5+deb12u3 | HIGH | 2.38.1-5+deb12u4 | 1 |
| dpkg | 1.21.22 | HIGH | none | 1 |
| gpgv | 2.2.40-1.1 | HIGH | 2.2.40-1.1+deb12u2 | 1 |
| gzip | 1.12-1 | HIGH | none | 1 |
| libacl1 | 2.3.1-3 | HIGH | none | 1 |
| libapt-pkg6.0 | 2.6.1 | HIGH | 2.6.2 | 1 |
| libblkid1 | 2.38.1-5+deb12u3 | HIGH | 2.38.1-5+deb12u4 | 1 |
| libc-bin | 2.36-9+deb12u9 | HIGH | 2.36-9+deb12u15, none | 2 |
| libc6 | 2.36-9+deb12u9 | HIGH | 2.36-9+deb12u15, none | 2 |
| libcap2 | 1:2.66-4 | HIGH | 1:2.66-4+deb12u3 | 1 |
| libgnutls30 | 3.7.9-2+deb12u3 | CRITICAL | 3.7.9-2+deb12u5, 3.7.9-2+deb12u7 | 7 |
| libgssapi-krb5-2 | 1.20.1-2+deb12u2 | HIGH | 1.20.1-2+deb12u5, none | 19 |
| libk5crypto3 | 1.20.1-2+deb12u2 | HIGH | 1.20.1-2+deb12u5, none | 19 |
| libkrb5-3 | 1.20.1-2+deb12u2 | HIGH | 1.20.1-2+deb12u5, none | 19 |
| libkrb5support0 | 1.20.1-2+deb12u2 | HIGH | 1.20.1-2+deb12u5, none | 19 |
| liblzma5 | 5.4.1-0.2 | HIGH | 5.4.1-1 | 1 |
| libmount1 | 2.38.1-5+deb12u3 | HIGH | 2.38.1-5+deb12u4 | 1 |
| libncursesw6 | 6.4-4 | HIGH | none | 1 |
| libpam-modules | 1.5.2-6+deb12u1 | HIGH | 1.5.2-6+deb12u3 | 1 |
| libpam-modules-bin | 1.5.2-6+deb12u1 | HIGH | 1.5.2-6+deb12u3 | 1 |
| libpam-runtime | 1.5.2-6+deb12u1 | HIGH | 1.5.2-6+deb12u3 | 1 |
| libpam0g | 1.5.2-6+deb12u1 | HIGH | 1.5.2-6+deb12u3 | 1 |
| libpcre2-8-0 | 10.42-1 | HIGH | 10.42-1+deb12u1, 10.42-1+deb12u2 | 4 |
| libsmartcols1 | 2.38.1-5+deb12u3 | HIGH | 2.38.1-5+deb12u4 | 1 |
| libsqlite3-0 | 3.40.1-2+deb12u1 | CRITICAL | 3.40.1-2+deb12u2, none | 9 |
| libssl3 | 3.0.15-1~deb12u1 | CRITICAL | 3.0.18-1~deb12u2, 3.0.19-1~deb12u2, 3.0.20-1~deb12u2, 3.0.22-1~deb12u2 | 9 |
| libsystemd0 | 252.33-1~deb12u1 | HIGH | none | 1 |
| libtinfo6 | 6.4-4 | HIGH | none | 1 |
| libudev1 | 252.33-1~deb12u1 | HIGH | none | 1 |
| libuuid1 | 2.38.1-5+deb12u3 | HIGH | 2.38.1-5+deb12u4 | 1 |
| libzstd1 | 1.5.4+dfsg2-5 | HIGH | 1.5.4+dfsg2-5+deb12u1 | 1 |
| login | 1:4.13+dfsg1-1+b1 | HIGH | 1:4.13.1+dfsg1-0+deb12u1 | 1 |
| mount | 2.38.1-5+deb12u3 | HIGH | 2.38.1-5+deb12u4 | 1 |
| ncurses-base | 6.4-4 | HIGH | none | 1 |
| ncurses-bin | 6.4-4 | HIGH | none | 1 |
| openssl | 3.0.15-1~deb12u1 | CRITICAL | 3.0.18-1~deb12u2, 3.0.19-1~deb12u2, 3.0.20-1~deb12u2, 3.0.22-1~deb12u2 | 9 |
| passwd | 1:4.13+dfsg1-1+b1 | HIGH | 1:4.13.1+dfsg1-0+deb12u1 | 1 |
| perl-base | 5.36.0-7+deb12u1 | CRITICAL | 5.36.0-7+deb12u2, 5.36.0-7+deb12u3, 5.36.0-7+deb12u4, none | 10 |
| util-linux | 2.38.1-5+deb12u3 | HIGH | 2.38.1-5+deb12u4 | 1 |
| util-linux-extra | 2.38.1-5+deb12u3 | HIGH | 2.38.1-5+deb12u4 | 1 |
| zlib1g | 1:1.2.13.dfsg-1 | CRITICAL | 1:1.2.13.dfsg-1+deb12u1, none | 2 |

**eclipse-temurin:21.0.8_9-jre** (CRITICAL/HIGH only; package, installed, fixed-in, count of CVEs)

| Package | Installed | Worst | Fixed in | CVEs |
|---|---|---|---|---|
| apt | 2.8.3 | HIGH | 2.8.4ubuntu0.1 | 1 |
| dirmngr | 2.4.4-2ubuntu17.3 | HIGH | 2.4.4-2ubuntu17.4 | 1 |
| gnupg | 2.4.4-2ubuntu17.3 | HIGH | 2.4.4-2ubuntu17.4 | 1 |
| gnupg-utils | 2.4.4-2ubuntu17.3 | HIGH | 2.4.4-2ubuntu17.4 | 1 |
| gpg | 2.4.4-2ubuntu17.3 | HIGH | 2.4.4-2ubuntu17.4 | 1 |
| gpg-agent | 2.4.4-2ubuntu17.3 | HIGH | 2.4.4-2ubuntu17.4 | 1 |
| gpgconf | 2.4.4-2ubuntu17.3 | HIGH | 2.4.4-2ubuntu17.4 | 1 |
| gpgsm | 2.4.4-2ubuntu17.3 | HIGH | 2.4.4-2ubuntu17.4 | 1 |
| gpgv | 2.4.4-2ubuntu17.3 | HIGH | 2.4.4-2ubuntu17.4 | 1 |
| keyboxd | 2.4.4-2ubuntu17.3 | HIGH | 2.4.4-2ubuntu17.4 | 1 |
| libapt-pkg6.0t64 | 2.8.3 | HIGH | 2.8.4ubuntu0.1 | 1 |
| libbrotli1 | 1.1.0-2build2 | HIGH | 1.1.0-2ubuntu0.1 | 1 |
| libc-bin | 2.39-0ubuntu8.6 | HIGH | 2.39-0ubuntu8.13 | 1 |
| libc6 | 2.39-0ubuntu8.6 | HIGH | 2.39-0ubuntu8.13 | 1 |
| libssl3t64 | 3.0.13-0ubuntu3.6 | HIGH | 3.0.13-0ubuntu3.11, 3.0.13-0ubuntu3.16 | 2 |
| locales | 2.39-0ubuntu8.6 | HIGH | 2.39-0ubuntu8.13 | 1 |
| login | 1:4.13+dfsg1-4ubuntu3.2 | HIGH | 1:4.13+dfsg1-4ubuntu3.4 | 1 |
| openssl | 3.0.13-0ubuntu3.6 | HIGH | 3.0.13-0ubuntu3.11, 3.0.13-0ubuntu3.16 | 2 |
| passwd | 1:4.13+dfsg1-4ubuntu3.2 | HIGH | 1:4.13+dfsg1-4ubuntu3.4 | 1 |

Notes: `python:3.12.8-slim-bookworm` is old (Debian 12.9), 9 CRITICAL / 150 HIGH, 89 of the CRITICAL/HIGH have no fixed package version yet (Debian); a newer `3.12.x-slim-bookworm` tag would clear the fixable ones (patch bump within 3.12; `requires-python` is `>=3.12,<3.13`). Python-layer: pip 24.3.1 has 5 MEDIUM and 1 LOW (fixed in pip 26.2.0). `eclipse-temurin:21.0.8_9-jre` (Ubuntu 24.04): 21 HIGH, all with fixed OS packages; a newer 21.x JRE tag clears them. `searxng` image: 0 findings reported, but Trivy detected no OS (python packages only), so OS packages were not assessed. Reachability: container-OS packages are mostly not called by the app (unknown per CVE).

## 4. Pinning check

Pinned well (state at audit time, before the upgrades in section 7: Boot parent and image tags below are the old ones): Python direct deps in `agent/pyproject.toml` are all `==`; `agent/requirements.txt` is hash-locked (`pip install --require-hashes --no-deps`); pip-audit and dev tools are `==`; Maven parent 3.5.6 and every property version in `web/pom.xml` are exact; `dependency-check-maven` 10.0.4 and `maven-enforcer` 3.5.0 are exact; images use exact tags (`python:3.12.8-slim-bookworm`, `maven:3.9.11-eclipse-temurin-21`, `eclipse-temurin:21.0.8_9-jre`, `ollama/ollama:0.9.6`, `searxng/searxng:2026.11.30-ac80ddb03`); no `:latest` anywhere in compose, Dockerfiles, Makefile or CI.

Unpinned or weakly pinned:

| Item | Location | Issue |
|---|---|---|
| `ubuntu-latest` runner | `.github/workflows/ci.yml` lines 18, 31, 40 | floating runner image |
| `actions/checkout@v4.2.2` | `.github/workflows/ci.yml` lines 21, 34, 43 | tag, not a commit SHA |
| All Docker base images | `agent/Dockerfile:4`, `web/Dockerfile:5,6`, `docker-compose.yml:250,273,290`, `Makefile:10` | tags only, no `@sha256:` digest (compose notes "pin a dated tag or digest for production") |
| Env override tags | `OLLAMA_IMAGE_TAG`, `SEARXNG_IMAGE_TAG` defaults in compose | exact defaults, but overridable |
| `pip install -q uv` | `Makefile:91` (`make lock`) | `uv` version not pinned |
| `pip install -e ".[dev]"` in test stage | `agent/Dockerfile:24` | direct deps are `==` pinned but transitive dev deps are not hash-locked |
| Maven transitive deps | `web/pom.xml` | versions come from the Spring Boot BOM (pinned by parent), no lock file or checksum verification |
| Docker `ENV AGENT_HMAC_SECRET` build warning | `agent/Dockerfile:25` (test stage) | Docker lint `SecretsUsedInArgOrEnv`; value is presumably a test dummy in the test target (unverified), not in runtime stage as far as seen |

## 5. Caveats

- Dependency-Check did not complete; there is no NVD-based result. Trivy fs on `web/` did not run. The only Java dependency evidence is OSV-Scanner, run while Maven Central was rate limiting this IP (HTTP 429, Retry-After about 30 min), so transitive coverage may be partial. Re-run `mvn dependency:resolve` once, then OSV/Trivy on a populated `~/.m2`, and re-run `make audit` with a free NVD API key held in the environment (not committed).
- Advisory dates and CVE numbers come from the live databases on the audit date; verify before acting.
- Severity counts use each advisory's own rating, not an environment-specific score.

## 6. Summary counts

| Tool | CRITICAL | HIGH | MEDIUM/MODERATE | LOW |
|---|---|---|---|---|
| gitleaks | 3 findings (generic-api-key, likely fixtures) | | | |
| Trivy fs (agent) | 1 | 2 | 1 | 0 |
| pip-audit (agent) | 4 orjson ids, severity not reported | | | |
| OSV-Scanner Python | 1 | 2 | 1 | 0 (+4 unrated PYSEC aliases) |
| OSV-Scanner Java (83 unique) | 16 | 28 | 29 | 10 |
| Trivy image python:3.12.8-slim-bookworm | 9 | 150 | 295 (+36 unknown) | 179 |
| Trivy image eclipse-temurin:21.0.8_9-jre | 0 | 21 | 519 | 148 |
| Trivy image searxng | 0 | 0 | 0 | 0 (OS not detected) |

## Applied upgrades (task 14, 2026-12-27)

Patch and minor bumps only. After each group `make test-java` passed (481 run, 0 failures, 4 skipped); after group C also `make test-py` (3081 passed, 1 skipped) and `make lint` (ruff and mypy clean). No test, guard, CSP or allowlist was edited.

| Group | Change | Result |
|---|---|---|
| A | `web/pom.xml` spring-boot parent 3.5.6 to 3.5.16 (latest 3.5.x on Maven Central). Resolved: Spring Framework 6.2.19, Spring Security 6.5.11, logback-core 1.5.34, micrometer-core 1.15.12, Thymeleaf and thymeleaf-spring6 3.1.5, assertj-core 3.27.7, jackson 2.21.4 | Java tests pass |
| B | `web/pom.xml` property overrides: `jackson-bom.version` 2.21.7, `tomcat.version` 10.1.62, `log4j2.version` 2.25.5; `owasp-sanitizer.version` 20240325.1 to 20260101.1 | Java tests pass (sanitizer API compatible) |
| C | `agent/Dockerfile` python 3.12.8 to 3.12.16-slim-bookworm; `web/Dockerfile` eclipse-temurin 21.0.8_9 to 21.0.13_9 JRE (both tags verified with `docker manifest inspect`) | Python tests, lint pass; web runtime stage builds |

Not reverted: nothing. Findings tables above are the pre-upgrade scan; the scans were not re-run after the upgrades.

## Deferred (needs your decision)

- Spring Framework 7.0.x and Spring Security 7.0.x (Spring Boot 4 migration): major. Covers GHSA-cqhh-73qg-8434, GHSA-j9f9-w8pj-32f8, GHSA-pc63-qcmh-9cmg, GHSA-96vf-qc2m-7q49, GHSA-53cv-4frm-9p27, GHSA-549f-4rpc-3rw9, GHSA-vj7f-9q44-g5xv, GHSA-jvvm-h938-83p5.
- spring-boot-autoconfigure / actuator GHSA-qrf8-rpgm-gx6r: no fix listed for 3.5; re-scan after the bump.
- orjson 3.13.0: no fixed release; left unchanged.
- Newer than audit targets but not applied: jackson 2.21.10, tomcat 10.1.63, log4j-api 2.25.6, sanitizer 20261226.1, Spring Boot 3.5.x later patches.
- Not re-verified: other images (`ollama/ollama:0.9.6`, `maven:3.9.11-eclipse-temurin-21`, searxng), pip 24.3.1 inside the Python image, digest pinning, and the full re-scan (OSV, Trivy, Dependency-Check with an NVD key).
- Lint prints a Docker warning `SecretsUsedInArgOrEnv` for `agent/Dockerfile` line 25 (test stage); unchanged.

## 7. Re-scan after the upgrades (2026-12-27)

Only OSV-Scanner v2.8.1 was re-run (same image tag, repo mounted read-only), on `web/pom.xml` and `agent/requirements.txt`. No Maven Central 429 appeared in the log this time (0 lines mention 429); it reported the same package counts as before (17 and 65). Raw JSON stays outside the repo. Caveat: the earlier run was rate limited and may have been incomplete, so the before and after counts are not perfectly like for like; the same-major fixes themselves are the same ones listed in 3.2.

| Scope | Before (unique advisories) | After | Remaining |
|---|---|---|---|
| Java (web) CRITICAL | 16 | 4 | GHSA-qrf8-rpgm-gx6r (spring-boot-autoconfigure, actuator-autoconfigure; no fix listed for 3.5.16), GHSA-cqhh-73qg-8434, GHSA-j9f9-w8pj-32f8, GHSA-pc63-qcmh-9cmg (spring-webmvc 6.2.19; fixed only in 7.0.9) |
| Java HIGH | 28 | 2 | GHSA-96vf-qc2m-7q49 (spring-beans), GHSA-53cv-4frm-9p27 (spring-web); both need 7.0.9 |
| Java MODERATE | 29 | 3 | GHSA-vj7f-9q44-g5xv, GHSA-jvvm-h938-83p5 (Spring Security, need 7.0.x), GHSA-549f-4rpc-3rw9 (spring-web, 7.0.9) |
| Java LOW | 10 | 0 | none |
| Java total | 83 | 9 | 8 need the Spring Framework 7 / Boot 4 major, 1 (qrf8) has no fix listed |
| Python (agent) | orjson 3.13.0: 1 CRITICAL, 2 HIGH, 1 MODERATE | unchanged | all four orjson advisories (GHSA-x24x-6cph-g679, GHSA-8w9h-qcf8-jg86, GHSA-gxwc-9pfr-x84p, GHSA-xx49-6mph-j9xm; OSV now lists them under their PYSEC ids) have no fixed release |

Not re-run (still as in sections 1 and 3.3, i.e. pre-upgrade): Trivy fs (agent and web), pip-audit, OWASP Dependency-Check (never completed), gitleaks, Trivy image scans of the two rebuilt base images (python 3.12.16 and temurin 21.0.13 tags are newer than the scanned ones but were not re-scanned), maven, ollama and searxng images. The base-image CVE table in 3.3 therefore describes the old tags.

## 8. Other security concerns noticed

From reading only; no behaviour was changed. Only concerns I verified in the code are listed.

| Rating | Where | Concern |
|---|---|---|
| High | `web/pom.xml` (Spring Framework 6.2.19 via Boot 3.5.16) | Three CRITICAL spring-webmvc advisories remain and are fixed only in 7.0.9. This is the dependency item above, repeated because it is the largest open risk. Exploitability for this app is unknown, not assessed. Needs your decision (Boot 4 migration). |
| Medium | `web/pom.xml` / actuator | GHSA-qrf8-rpgm-gx6r (CRITICAL) has no listed fix for 3.5. Mitigation seen: `web/src/main/resources/application.yml:35-41` exposes only `health` with `show-details: never`, and `docker-compose.yml:17` binds the port to 127.0.0.1. I did not confirm the advisory's precondition. |
| Low | `web/src/main/resources/application.yml:12`, `docker-compose.yml:22` | Session cookie `secure` and `APP_COOKIE_SECURE` default to `false`, and HSTS is then disabled (`SecurityConfig.java:44-48`). Acceptable on localhost; must be set to true behind HTTPS before any public deployment. |
| Low | `agent/Dockerfile:25` | `ENV AGENT_HMAC_SECRET=test-secret-...` in the test stage only (build lint warning). A dummy value, not in the runtime stage (`USER` and `EXPOSE` at lines 35-36 belong to the runtime stage). Could be passed at run time instead. |
| Low | `agent/app/main.py:188`, `agent/app/security.py:80-82` | The HMAC replay cache is in memory (`TTLCache`, 100,000 entries). A restart or a second agent replica allows replay of a captured request inside the skew window. A replay needs a captured valid signed request; the agent is not published on any port. |
| Low | `agent/app/orchestration/enrich.py:500` | Broad `except Exception` around an LLM enrichment step. Deliberate and annotated (`noqa: BLE001`): it logs only `type(exc).__name__` (no content, no PII) and falls back to rule-based text. Not a security hole; it can hide a bug as an "ERROR" fallback. The same pattern repeats at lines 962 to 1623. |
| Low | `agent/app/services/netguard.py:176` | The connection is pinned to the first resolved IP only (`ips[0]`), after all addresses passed the public check. No bypass found; just no failover. |
| None found | `agent/app/services/netguard.py`, `agent/app/tools/web.py` | SSRF guard reviewed: scheme and userinfo checks, IP-literal and single-label host rejection, internal suffix list, all resolved IPs must be global, IPv4-mapped IPv6 unwrapped, IP pinning with SNI, manual redirects (max 3) re-validated per hop, size and content-type caps. |
| None found | `agent/app/security.py`, `web/.../client/HmacSigner.java` | HMAC: constant-time compares (`hmac.compare_digest`), timestamp skew, nonce length limit, nonce stored only after a valid signature, rotation key, all secrets compared to keep timing uniform. The Java signer uses `MessageDigest`/HMAC from the JDK; body hash matches the contract. |
| None found | `web/.../config/SecurityConfig.java:28-31, 38-52` | CSP has no `unsafe-inline` or `unsafe-eval`, `object-src 'none'`, `frame-ancestors 'none'`, frame deny, referrer policy, nosniff; CSRF enabled; session fixation migration. |
| None found | `docker-compose.yml:17`, `docker-compose.host-llm.yml` | Only `web` publishes a port, on 127.0.0.1. The `OLLAMA_HOST=0.0.0.0` setting (line 253) is inside internal networks with no published port; the host-llm file itself warns about LAN exposure. |
| None found | `agent/Dockerfile:32-35`, `web/Dockerfile:28-31` | Both runtime images run as non-root uid 10001 with a nologin shell; web and others use `cap_drop: [ALL]`, `no-new-privileges`, read-only root filesystem (`docker-compose.yml:36-40, 240-296`). Not verified: which user the upstream `ollama` and `searxng` images run as. |
| None found | Spring actuator | Only `health` exposed, details hidden, `/actuator/health` the only actuator path permitted without login. |
