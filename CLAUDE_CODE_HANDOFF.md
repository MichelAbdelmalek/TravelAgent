# Prompt to paste into Claude Code

Open Claude Code in `~/Downloads/TravelAgent` and paste the prompt below.

---

Read CLAUDE.md, then docs/process/PLAN_AMENDMENT_OSS.md, and skim PLAN.md. The coding is complete. Your job is to build, test and run the full stack in Docker on this Mac and fix whatever breaks. Work in this order and stop to show me any decision that changes architecture or security.

1. **Prereqs**: check `docker version` and `docker compose version` (need v2.20+). Check that Docker Desktop has at least 16 GB of memory; tell me if it has less.
2. **Java build** (never compiled so far): run `make test-java`. It runs `mvn test` in a maven:3.9.11-eclipse-temurin-21 container. Fix compile and test failures with minimal changes. Watch these first:
   - openhtmltopdf `withHtmlContent(html, null)` with a null base URI;
   - the OWASP sanitizer keeping the order of `rel="noopener noreferrer nofollow"`;
   - unversioned `/webjars/bootstrap-icons/...` paths, which need webjars-locator-lite;
   - Thymeleaf `\_\_i\_\_` escaping in `wizard.html`.
3. **Python tests**: run `make test-py` and `make lint`. They should already pass (179 tests).
4. **Images**: run `make init`, then `docker compose build`. Fix the Dockerfiles if needed (web and agent both have a `runtime` target).
5. **Image tags**: pin `searxng/searxng` to a dated tag instead of `latest`. Confirm the searxng healthcheck command exists in that image; `wget` may be missing, so switch to a Python one-liner if needed. Confirm the `ollama/ollama` tag in `.env.example` exists, and bump it to a current stable tag if not.
6. **Run**: run `make up`. Watch `make logs` until `ollama-init` has pulled the model and every service is healthy (`make ps`). If the Mac is slow on CPU, set `LLM_MODEL_*=qwen3:8b` in `.env`.
7. **End-to-end**: open http://127.0.0.1:8080 and submit a real trip. For example: 2 Lebanese adults living in Lebanon, going to France for 10 days in April 2027, budget 5000 USD, vegetarian. Check:
   - every tab renders;
   - the links are real;
   - the visa tab points to official sources (france-visas.gouv.fr and the VFS/TLS centre for Lebanon);
   - PDF, Markdown and JSON export work;
   - the logs contain no traveler names.
8. **Verify external APIs**:
   - Check that Amadeus Self-Service (test env) still accepts new keys. If it does not, keep the code but document that the app falls back to web search plus deep links.
   - Confirm the Frankfurter FX base URL (`FX_API_BASE_URL`) still works without redirects; the newer endpoint is api.frankfurter.dev/v1.
9. **Wrap-up**:
   - Update the README "Current status" section.
   - Run `make audit`. Report any high or critical CVEs and fix them by bumping pinned versions.
   - Summarize what you changed.

Security constraints:
- Never print or commit `.env` values.
- Do not publish any port other than `127.0.0.1:8080`.
- Do not disable CSRF, HMAC, the SSRF guard or the link provenance check to make tests pass. Fix the root cause instead.
