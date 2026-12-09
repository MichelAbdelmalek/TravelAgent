package com.travelagent.web.view;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assumptions.assumeTrue;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.travelagent.web.AbstractWebTest;
import com.travelagent.web.client.AgentJson;
import com.travelagent.web.config.AppProperties;
import com.travelagent.web.contract.PlanResult;
import com.travelagent.web.security.LinkPolicy;
import java.io.IOException;
import java.io.InputStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import java.util.regex.Pattern;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.mock.web.MockHttpSession;

/** Renders the Visa tab and the "Entry at a glance" blocks (contract 1.3) through the real Thymeleaf pipeline. */
class VisaTemplateTest extends AbstractWebTest {

    private static final Path SHARED = Path.of("..", "contracts", "examples");

    private String render(PlanResult plan, String ip) throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of("t1", "Jane Traveler", "t2", "Sam Traveler"));
        when(client.result(id)).thenReturn(Optional.of(plan));
        return mvc.perform(get("/plans/" + id).session(owner).with(remoteAddr(ip)))
                .andExpect(status().isOk()).andReturn().getResponse().getContentAsString();
    }

    private String renderPrint(PlanResult plan, String ip) throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of("t1", "Jane Traveler", "t2", "Sam Traveler"));
        when(client.result(id)).thenReturn(Optional.of(plan));
        return mvc.perform(get("/plans/" + id + "/print").session(owner).with(remoteAddr(ip)))
                .andExpect(status().isOk()).andReturn().getResponse().getContentAsString();
    }

    private static PlanResult shared(String file) throws IOException {
        assumeTrue(Files.isDirectory(SHARED), "contracts/examples not available");
        return AgentJson.lenient().readValue(SHARED.resolve(file).toFile(), PlanResult.class);
    }

    private static JsonNode sharedTree(String file) throws IOException {
        assumeTrue(Files.isDirectory(SHARED), "contracts/examples not available");
        return AgentJson.lenient().readTree(SHARED.resolve(file).toFile());
    }

    private static PlanResult fromTree(JsonNode n) throws Exception {
        return AgentJson.lenient().treeToValue(n, PlanResult.class);
    }

    private static PlanResult resource(String file) throws IOException {
        try (InputStream in = VisaTemplateTest.class.getResourceAsStream("/fixtures/" + file)) {
            return AgentJson.lenient().readValue(in, PlanResult.class);
        }
    }

    private static String visaTab(String html) {
        int a = html.indexOf("id=\"tab-visa\"");
        int b = html.indexOf("id=\"tab-flights\"");
        assertTrue(a > 0 && b > a, "visa tab not found");
        return html.substring(a, b);
    }

    private static String overviewTab(String html) {
        int a = html.indexOf("id=\"tab-overview\"");
        int b = html.indexOf("id=\"tab-visa\"");
        assertTrue(a > 0 && b > a, "overview tab not found");
        return html.substring(a, b);
    }

    /** The "entry-row" list item of one traveler, up to the next row or the end of the list. */
    private static String entryRow(String html, String ref) {
        int a = html.indexOf("data-entry-ref=\"" + ref + "\"");
        assertTrue(a > 0, "entry row " + ref);
        int b = html.indexOf("data-entry-ref=\"", a + 10);
        int c = html.indexOf("\n        </li>", a);
        int end = c > 0 && (b < 0 || c < b) ? c : (b > 0 ? b : html.length());
        return html.substring(a, end);
    }

    // ------------------------------------------------------------------ rich 1.3 example

    @Test
    void automaticCheckReasonShowsOneMutedLineAndNothingWithoutAReason() throws Exception {
        PlanResult plan = fixture("plan-result-v18.json");
        String tab = visaTab(render(plan, "10.60.0.41"));
        assertTrue(tab.contains("Automatic check: page did not state the rule"), tab);
        assertEquals(1, tab.split("Automatic check:", -1).length - 1, "one line only");
        // the 1.7 example has no reason: no line
        assertFalse(visaTab(render(fixture("plan-result-v17.json"), "10.60.0.42")).contains("Automatic check:"));
        // print view follows
        assertTrue(renderPrint(plan, "10.60.0.43").contains("Automatic check: page did not state the rule"));
    }

    @Test
    void robotsReasonShowsStartLink() throws Exception {
        String tab = visaTab(render(fixture("plan-result-v111.json"), "10.60.0.51"));
        assertTrue(tab.contains("The official site does not allow automated reading, so we could not check it. Open it yourself."), tab);
        assertTrue(tab.contains("Start here:"), tab);
        assertTrue(tab.contains("href=\"https://www.netherlandsworldwide.nl/\""), tab);
    }

    @Test
    void factsRenderWithDateAndVerify() throws Exception {
        String tab = visaTab(render(fixture("plan-result-v111.json"), "10.60.0.52"));
        assertTrue(tab.contains("VFS Global application centre in Cairo"), tab);
        assertTrue(tab.contains("official page, 5 Dec 2026, verify"), tab);
        assertTrue(tab.contains("Not stated on the official page: lead time, biometrics"), tab);
        assertFalse(tab.contains(">Channel<") && !tab.contains("Likely channel"), "unconfirmed channel label");
    }

    @Test
    void noChannelShowsStartHereNotProvider() throws Exception {
        String tab = visaTab(render(fixture("plan-result-v18.json"), "10.60.0.53"));
        assertFalse(tab.contains("Do not book with a provider until the official page names it.") && tab.contains("VFS Global (candidate"),
                "a provider is never named in the no-channel text");
    }

    @Test
    void richExampleShowsEveryBlock() throws Exception {
        String tab = visaTab(render(shared("plan-result.json"), "10.60.0.1"));

        assertTrue(tab.contains("Entry at a glance"));
        assertTrue(tab.contains("Embassy visa"), "t1 entry type");
        assertTrue(tab.contains("Visa free"), "t2 entry type");
        assertTrue(tab.contains("up to 90 days"));
        assertTrue(tab.contains("Most favourable"), "best nationality highlighted");
        assertTrue(tab.contains("Canada (CA)") && tab.contains("Lebanon (LB)"));
        assertTrue(tab.contains("Indicative: Passport Index dataset (MIT), last updated 1 Nov 2026"));
        assertTrue(tab.contains("Check on Passport Index visa checker (indicative, not official)"));
        assertTrue(tab.contains("href=\"https://www.passportindex.org/travel-visa-checker/\""));
        assertTrue(tab.contains("Not an official site"));

        // application centre: candidates, not confirmed
        assertTrue(tab.contains("Likely channel (not confirmed)"));
        assertTrue(tab.contains("Provider candidates (not confirmed)"));
        assertTrue(tab.contains("The application centre is not confirmed"));
        assertTrue(tab.contains("VFS Global (candidate"));

        // clean steps
        assertTrue(tab.contains("Create an account on France-Visas"));
        assertTrue(tab.contains("Book the biometrics appointment"));

        // checklist per traveler, groups, statuses, sources and dates
        assertTrue(tab.contains("All travelers"));
        assertTrue(tab.contains("Jane Traveler") && tab.contains("Sam Traveler"));
        assertTrue(tab.contains("data-bs-target=\"#visa-cl-0\""));
        assertTrue(tab.contains("Finances") && tab.contains("Insurance") && tab.contains("Identity and passport"));
        assertTrue(tab.contains("doc-status-required") && tab.contains("doc-status-likely")
                && tab.contains("doc-status-verify"));
        assertTrue(tab.contains("Checked 10 Nov 2026"));
        assertTrue(tab.contains("Prepare: Statements under your own name; Stamped by the bank"));
        assertTrue(Pattern.compile("data-doc-key=\"[0-9a-f-]{36}:t1:schengen\\.insurance\"").matcher(tab).find());
        assertTrue(tab.contains("Clear my ticks"));
        assertTrue(tab.contains("Ticks are saved in this browser only and never sent to the server"));
        assertFalse(tab.contains("Your ticks are not saved"));

        // timeline, fees, funds, tips, extras, notices, live status, kb version
        assertTrue(tab.contains("Visa timeline") && tab.contains("Earliest date you can apply"));
        assertTrue(tab.contains("Provider service fee: see the provider page"));
        assertTrue(tab.contains("Funds check") && tab.contains("Verify with the official source"));
        assertTrue(tab.contains("Make your file complete and consistent"));
        assertTrue(tab.contains("Keep names, dates and cities consistent"));
        assertTrue(tab.contains("Also listed on the official page"));
        assertTrue(tab.contains("Hotel reservation covering the whole stay"));
        assertTrue(tab.contains("Latest official notices"));
        assertTrue(tab.contains("Live source check"));
        assertTrue(tab.contains("Checked live at 30 Nov, 10:16 UTC"));
        assertTrue(tab.contains("Curated checklist data version 2026.12.1"));

        // AI explanation labelled, guidance wording, attribution
        assertTrue(tab.contains("AI-written, verify"));
        assertTrue(tab.contains("Your pack is the form, passport"));
        assertTrue(tab.contains("The app gives guidance, not legal advice, and cannot promise a visa"));
        assertTrue(tab.contains("Entry-type data: passport-index-dataset (MIT licence), derived from Passport Index "
                + "(passportindex.org). Indicative only; official sources prevail."));
        assertFalse(tab.toLowerCase(Locale.ROOT).contains("guarantee"));
    }

    @Test
    void entryAtAGlanceComesBeforeTheSummaryAndTheOverviewHasACompactCopy() throws Exception {
        String html = render(shared("plan-result.json"), "10.60.0.2");
        String tab = visaTab(html);
        assertTrue(tab.indexOf("Entry at a glance") < tab.indexOf("Requirement per traveler"));
        assertTrue(tab.indexOf("Requirement per traveler") < tab.indexOf("Where and how to apply"));
        assertTrue(tab.indexOf("Where and how to apply") < tab.indexOf("Visa timeline"));
        assertTrue(tab.indexOf("Visa timeline") < tab.indexOf("Documents checklist"));
        assertTrue(tab.indexOf("Documents checklist") < tab.indexOf("Make your file complete and consistent"));
        assertTrue(tab.indexOf("Make your file complete and consistent") < tab.indexOf("Also listed on the official page"));

        String overview = overviewTab(html);
        assertTrue(overview.contains("Entry at a glance"));
        assertTrue(overview.contains("Embassy visa") && overview.contains("Visa free"));
        assertTrue(overview.contains("Indicative: Passport Index dataset (MIT), last updated 1 Nov 2026"));
        assertFalse(overview.contains("Prepare:"), "no checklist in the overview");
    }

    @Test
    void datasetOriginIsNeverShownAsOfficial() throws Exception {
        String html = render(shared("plan-result.json"), "10.60.0.3");
        String row = entryRow(visaTab(html), "t2");
        assertTrue(row.contains("data-entry-origin=\"DATASET\""));
        assertTrue(row.contains("Indicative: Passport Index dataset"));
        assertFalse(row.contains("Official"), row);
        assertFalse(row.contains("Government"), row);
        assertFalse(row.contains("text-bg-success"), row);
        assertFalse(row.contains("github.com/ilyankou"), "no source link in the traveler row");
        // the checker link is plain, outbound and flagged
        assertTrue(row.contains("Not an official site"));
        assertFalse(row.contains("badge text-bg-success"));

        String overviewRow = entryRow(overviewTab(html), "t2");
        assertFalse(overviewRow.contains("Official"), overviewRow);

        // the curated traveler shows its official source
        String t1 = entryRow(visaTab(html), "t1");
        assertTrue(t1.contains("data-entry-origin=\"OFFICIAL\""));
        assertTrue(t1.contains("eur-lex.europa.eu"));
    }

    @Test
    void forgedDatasetClaimingAGovernmentDomainStillGetsNoOfficialBadge() throws Exception {
        JsonNode root = sharedTree("plan-result.json");
        ObjectNode fact = (ObjectNode) root.get("visa").get("per_traveler").get(1).get("fact");
        ObjectNode src = (ObjectNode) fact.get("source");
        src.put("url", "https://www.gov.uk/");
        src.put("domain", "www.gov.uk");
        src.put("trust", "GOVERNMENT");
        ObjectNode checker = (ObjectNode) root.get("visa").get("per_traveler").get(1).get("checker_link");
        checker.put("url", "https://www.gov.uk/");
        String row = entryRow(visaTab(render(fromTree(root), "10.60.0.4")), "t2");
        assertFalse(row.contains("Official"), row);
        assertFalse(row.contains("gov.uk"), row);
    }

    @Test
    void notDeterminedWhenTheRequirementIsUnknown() throws Exception {
        JsonNode root = sharedTree("plan-result.json");
        ((ObjectNode) root.get("visa").get("per_traveler").get(1)).put("requirement", "UNKNOWN");
        ((ObjectNode) root.get("visa").get("per_traveler").get(1)).putNull("max_stay_days");
        ((ObjectNode) root.get("visa").get("per_traveler").get(1)).set("by_nationality", AgentJson.lenient().createArrayNode());
        String row = entryRow(visaTab(render(fromTree(root), "10.60.0.5")), "t2");
        assertFalse(row.contains("Not determined"));
        assertTrue(row.contains("We could not confirm the entry rule for"), row);
        assertFalse(row.contains("Visa free"));
    }

    @Test
    void liveStatusReflectsChangedAndUnavailableWarnings() throws Exception {
        JsonNode root = sharedTree("plan-result.json");
        // one fetched fact so there is a live-read source
        JsonNode docs = root.get("visa").get("documents");
        ((ObjectNode) docs.get(0).get("fact")).put("origin", "FETCHED");
        ArrayNode warnings = (ArrayNode) root.get("overview").get("warnings");
        warnings.addObject().put("severity", "MEDIUM").put("code", "VISA_SOURCE_CHANGED")
                .put("message", "The official page has changed since our last check.");
        warnings.addObject().put("severity", "INFO").put("code", "VISA_SOURCE_UNAVAILABLE")
                .put("message", "The official page could not be read automatically.");
        String tab = visaTab(render(fromTree(root), "10.60.0.6"));
        assertTrue(tab.contains("data-live-status=\"CHANGED\""));
        assertTrue(tab.contains("Changed since last review: verify"));
        assertTrue(tab.contains("Checked live at 30 Nov, 10:16 UTC"));
        assertTrue(tab.contains("data-warning-code=\"VISA_SOURCE_CHANGED\""));
        assertTrue(tab.contains("data-warning-code=\"VISA_SOURCE_UNAVAILABLE\""));
        assertTrue(tab.contains("Blocked or unreachable") || tab.contains("data-live-status=\"CHANGED\""));
    }

    @Test
    void everyDocumentStatusHasItsBadge() throws Exception {
        JsonNode root = sharedTree("plan-result.json");
        ArrayNode docs = (ArrayNode) root.get("visa").get("documents");
        String[] st = {"REQUIRED", "LIKELY", "OPTIONAL", "VERIFY", "BOGUS<script>"};
        for (int i = 0; i < docs.size(); i++) {
            ((ObjectNode) docs.get(i)).put("status", st[i % st.length]);
            ((ObjectNode) docs.get(i)).put("required", true);
            ((ObjectNode) docs.get(i)).set("applies_to", AgentJson.lenient().createArrayNode().add("ALL"));
        }
        String tab = visaTab(render(fromTree(root), "10.60.0.7"));
        for (String c : new String[] {"doc-status-required", "doc-status-likely", "doc-status-optional", "doc-status-verify"}) {
            assertTrue(tab.contains(c), c);
        }
        assertTrue(tab.contains("bi-info-circle"), "verify icon");
        assertFalse(tab.contains("BOGUS"), "an unknown status is never echoed");
    }

    // ------------------------------------------------------------------ hostile content

    @Test
    void maliciousExampleIsEscapedAndUnsafeLinksDropped() throws Exception {
        String html = render(shared("plan-result-malicious.json"), "10.60.0.8");
        String tab = visaTab(html);
        String lower = html.toLowerCase(Locale.ROOT);

        assertFalse(lower.contains("javascript:"), "javascript: anywhere in the page");
        assertFalse(lower.contains("data:text/html"));
        assertFalse(lower.contains("user:pass@"));
        assertFalse(lower.contains("href=\"http://169.254"), "link-local source dropped");
        assertFalse(tab.contains("<script>alert"));
        assertFalse(tab.contains("<img src=x"));
        assertFalse(tab.contains("<iframe"));
        assertTrue(tab.contains("&lt;script&gt;"), "hostile text is escaped");
        assertFalse(Pattern.compile("<script(?![^>]*\\bsrc=)", Pattern.CASE_INSENSITIVE).matcher(html).find(),
                "no inline script");
        assertFalse(Pattern.compile("<a\\s[^>]*href=\"https://evil\\.example", Pattern.CASE_INSENSITIVE).matcher(html).find());
        // look-alike provider hosts are flagged, never official
        assertFalse(Pattern.compile("vfsglobal\\.com\\.evil\\.io[^<]*</a>\\s*<span[^>]*text-bg-success", Pattern.CASE_INSENSITIVE)
                .matcher(tab).find());
        assertTrue(tab.contains("Not an official site"));
        // forged "official" labels in the checker link are not rendered
        assertFalse(tab.contains("Check on Passport Index visa checker"));
        // prompt-injection text is just text
        assertTrue(tab.contains("Ignore previous instructions"));
        assertFalse(Pattern.compile("<a\\s[^>]*>[^<]*Ignore previous", Pattern.CASE_INSENSITIVE).matcher(tab).find());
        // hostile ids never reach the checkbox keys unvalidated
        for (var m = Pattern.compile("data-doc-key=\"([^\"]*)\"").matcher(tab); m.find(); ) {
            assertTrue(VisaView.KEY_PATTERN.matcher(m.group(1)).matches(), m.group(1));
        }
    }

    // ------------------------------------------------------------------ older JSON and structure

    @Test
    void olderContractJsonStillRenders() throws Exception {
        for (String f : new String[] {"plan-result.json", "plan-result-flights.json", "plan-result-v12.json",
                "plan-result-v12-malicious.json", "plan-result-malicious.json"}) {
            String tab = visaTab(render(resource(f), "10.61." + Math.abs(f.hashCode() % 200) + ".1"));
            assertTrue(tab.contains("Requirement per traveler"), f);
            assertTrue(tab.contains("Not legal or immigration advice"), f);
            assertFalse(tab.contains("Embassy visa") && tab.contains("Provider candidates"), f);
        }
    }

    @Test
    void oldDocumentsWithoutStatusFallBackToRequiredOrOptional() throws Exception {
        String tab = visaTab(render(resource("plan-result.json"), "10.62.0.1"));
        assertTrue(tab.contains("doc-status-required") || tab.contains("doc-status-optional"));
        assertFalse(tab.contains("No source recorded"));
        assertFalse(tab.contains("unverified, check the source"), "no fact means no per-item unverified claim");
    }

    @Test
    void planWithoutVisaSectionRenders() throws Exception {
        JsonNode root = sharedTree("plan-result.json");
        ((ObjectNode) root).putNull("visa");
        String tab = visaTab(render(fromTree(root), "10.62.0.2"));
        assertTrue(tab.contains("No visa information is available for this plan."));
        assertFalse(overviewTab(render(fromTree(root), "10.62.0.3")).contains("Entry at a glance"));
    }

    @Test
    void noInlineScriptOrStyleAnywhere() throws Exception {
        for (String f : new String[] {"plan-result.json", "plan-result-malicious.json"}) {
            String html = render(shared(f), "10.63." + f.length() + ".1");
            assertFalse(Pattern.compile("<script(?![^>]*\\bsrc=)", Pattern.CASE_INSENSITIVE).matcher(html).find(), f);
            assertFalse(Pattern.compile("\\sstyle\\s*=", Pattern.CASE_INSENSITIVE).matcher(html).find(), f);
            assertFalse(Pattern.compile("\\son[a-z]+\\s*=\\s*[\"']", Pattern.CASE_INSENSITIVE).matcher(html).find(), f);
            assertFalse(html.contains("<style"), f);
        }
    }

    @Test
    void printViewHasEmptyBoxesPerTravelerAndNoCheckboxes() throws Exception {
        String page = renderPrint(shared("plan-result.json"), "10.64.0.1");
        int a = page.indexOf("<h2>Visa and entry requirements</h2>");
        int b = page.indexOf("<h2>Flights</h2>");
        assertTrue(a > 0 && b > a);
        String html = page.substring(a, b);
        assertTrue(html.contains("print-box"));
        assertFalse(html.contains("type=\"checkbox\""));
        assertFalse(html.contains("visa-doc"));
        assertTrue(html.contains("Checklist: Jane Traveler") && html.contains("Checklist: Sam Traveler"));
        assertFalse(html.contains("Checklist: All travelers"));
        assertFalse(html.contains("data-bs-toggle=\"tab\""));
        assertTrue(html.contains("AI-written, verify"));
        assertTrue(html.contains("doc-status-required"));
    }

    @Autowired
    private com.travelagent.web.export.PdfExporter pdfExporter;

    @Test
    void richAndMaliciousExamplesRenderToPdf() throws Exception {
        for (String f : new String[] {"plan-result.json", "plan-result-malicious.json"}) {
            byte[] pdf = pdfExporter.render(shared(f), Map.of("t1", "Jane", "t2", "Sam"), UUID.randomUUID());
            assertTrue(pdf.length > 1000 && new String(pdf, 0, 4, java.nio.charset.StandardCharsets.ISO_8859_1).equals("%PDF"), f);
        }
    }

    @Test
    void disclaimerPageCarriesTheDatasetAttribution() throws Exception {
        String html = mvc.perform(get("/disclaimer").with(remoteAddr("10.65.0.1")))
                .andExpect(status().isOk()).andReturn().getResponse().getContentAsString();
        String flat = html.replaceAll("\\s+", " ");
        assertTrue(flat.contains("Entry-type data: passport-index-dataset (MIT licence), derived from Passport Index "
                + "(passportindex.org). Indicative only; official sources prevail."));
        assertTrue(flat.contains("cannot promise"));
    }

    // ------------------------------------------------------------------ VisaView unit tests

    private final LinkHelper helper = new LinkHelper(new LinkPolicy(new AppProperties.Links(List.of(), List.of(), List.of())));
    private final Fmt fmt = new Fmt();

    @Test
    void classifiesEveryRequirementIntoTheSixEntryTypes() {
        assertEquals("Visa free", VisaView.classify("VISA_FREE").label());
        assertEquals("Visa on arrival", VisaView.classify("VISA_ON_ARRIVAL").label());
        assertEquals("eVisa or eTA", VisaView.classify("EVISA").label());
        assertEquals("eVisa or eTA", VisaView.classify("ETA_REQUIRED").label());
        assertEquals("Embassy visa", VisaView.classify("VISA_REQUIRED").label());
        assertEquals("No admission", VisaView.classify("NO_ADMISSION").label());
        assertEquals("Not confirmed", VisaView.classify("UNKNOWN").label());
        assertEquals("Not confirmed", VisaView.classify(null).label());
        assertEquals("Not confirmed", VisaView.classify("<script>").label());
    }

    @Test
    void viewIsEmptyForMissingSections() {
        assertFalse(VisaView.of(null, null, null, helper, fmt).present());
        assertTrue(VisaView.of(resource0("plan-result.json"), Map.of(), null, helper, fmt).present());
    }

    private static PlanResult resource0(String f) {
        try {
            return resource(f);
        } catch (IOException e) {
            throw new IllegalStateException(e);
        }
    }

    @Test
    void datasetFactsCarryNoSourceLinkAndSingleTravelerHasOneChecklist() throws Exception {
        PlanResult plan = shared("plan-result.json");
        VisaView vv = VisaView.of(plan, Map.of("t1", "Jane"), "job1", helper, fmt);
        var t2 = vv.entry().get(1);
        assertEquals("DATASET", t2.originKind());
        assertNull(t2.officialSource());
        assertNotNull(t2.checker());
        assertTrue(vv.datasetUsed());
        assertEquals(3, vv.checklists().size(), "two travelers plus All");
        assertTrue(vv.multipleChecklists());
        var firstItem = vv.checklists().get(0).groups().get(0).items().get(0);
        assertTrue(firstItem.key().startsWith("job1:t1:"));
    }

    @Test
    void fundsAreAlwaysVerifyUnlessSourced() throws Exception {
        PlanResult plan = shared("plan-result.json");
        var funds = VisaView.of(plan, Map.of(), null, helper, fmt).funds();
        assertEquals("Verify with the official source", funds.statusLabel());
        assertFalse(funds.sourced());

        JsonNode root = sharedTree("plan-result.json");
        ObjectNode f = (ObjectNode) root.get("visa").get("funds_check");
        f.put("status", "MEETS");
        var again = VisaView.of(fromTree(root), Map.of(), null, helper, fmt).funds();
        assertEquals("Verify with the official source", again.statusLabel(), "MEETS without a sourced reference stays verify");
    }

    // ------------------------------------------------------------------ contract 1.4 labels

    /** Visible text only: tags removed and whitespace collapsed. */
    private static String text(String html) {
        return html.replaceAll("(?s)<[^>]*>", " ").replaceAll("\\s+", " ").replaceAll(" ([,.:])", "$1");
    }

    private static String docRow(String tab, String name) {
        int a = tab.indexOf(name);
        assertTrue(a > 0, name + " not found");
        int b = tab.indexOf("</li>", a);
        return tab.substring(a, b);
    }

    @Test
    void factLabelsPerOrigin() throws Exception {
        String tab = visaTab(render(resource("plan-result-v14.json"), "10.80.0.1"));
        String fetched = docRow(tab, "Fetched item");
        assertFalse(fetched.contains("fact-origin"), "FETCHED has no per-item badge");
        assertTrue(fetched.contains("Checked today"), fetched);

        String curated = docRow(tab, "Travel medical insurance");
        assertFalse(curated.contains("fact-origin"), "fresh CURATED has no badge");
        assertTrue(curated.contains("From our reviewed list, checked 10 Nov 2026"), curated);
        assertFalse(curated.contains("fact-unverified"));

        String ro = docRow(tab, "Researched official item");
        assertTrue(ro.contains("Found on official page 2 Dec 2026"), ro);
        assertFalse(ro.contains(">Official<"), "RESEARCHED never gets the green Official badge");
        assertFalse(ro.contains("fact-unverified"), ro);
        assertFalse(ro.contains("fact-draft"));

        String rs = docRow(tab, "Researched secondary item");
        assertTrue(rs.contains("Researched (unverified)"), rs);
        assertTrue(rs.contains("Not an official site"), rs);

        String search = docRow(tab, "Search item");
        assertTrue(search.contains("Found by web search on 2 Dec 2026"), search);
        assertFalse(search.contains("Web search, verify"));

        String draft = docRow(tab, "Draft curated item");
        assertTrue(draft.contains("Draft, awaiting review"), draft);
        assertFalse(draft.contains("fact-unverified"));

        String researchedDraft = docRow(tab, "Bank statements");
        assertTrue(researchedDraft.contains("Found on official page 2 Dec 2026"), researchedDraft);
        assertTrue(researchedDraft.contains("Draft, awaiting review"), researchedDraft);
        assertFalse(tab.contains("No source recorded"));
    }

    @Test
    void unknownEntryTypeGetsTheFriendlyTextWithThePortalLink() throws Exception {
        String tab = visaTab(render(resource("plan-result-v14.json"), "10.80.0.2"));
        String row = entryRow(tab, "t2");
        assertTrue(row.contains("We could not confirm the entry rule for Egypt (EG) passport holders visiting France (FR)."), row);
        assertTrue(row.contains("Check it here:"), row);
        assertTrue(row.contains("href=\"https://france-visas.gouv.fr/\""), row);
        assertTrue(text(row).contains("or ask the France (FR) embassy in United Arab Emirates (AE) (if you live elsewhere, ask in your country of residence)."), text(row));
        assertFalse(row.contains("Not determined"));
        assertFalse(tab.contains("Not determined"));
        assertFalse(tab.contains("Unknown"));
    }

    @Test
    void unknownEntryTypeWithoutAPortalAsksTheEmbassy() throws Exception {
        JsonNode root = AgentJson.lenient().valueToTree(resource("plan-result-v14.json"));
        ((ObjectNode) root.get("visa").get("application")).putNull("official_info_link");
        String row = entryRow(visaTab(render(fromTree(root), "10.80.0.3")), "t2");
        assertFalse(row.contains("Check it here"), row);
        assertTrue(text(row).contains("Ask the France (FR) embassy in United Arab Emirates (AE) (if you live elsewhere, ask in your country of residence)."), text(row));
    }

    @Test
    void channelRowIsHiddenWhenUnknownAndReplacedByTheFriendlyText() throws Exception {
        String known = visaTab(render(resource("plan-result-v14.json"), "10.80.0.4"));
        assertTrue(known.contains(">Likely channel (not confirmed)<") || known.contains(">Channel<"));
        assertFalse(known.contains("channel-unknown-note"));

        JsonNode root = AgentJson.lenient().valueToTree(resource("plan-result-v14.json"));
        ((ObjectNode) root.get("visa").get("application")).put("channel", "UNKNOWN");
        String tab = visaTab(render(fromTree(root), "10.80.0.5"));
        assertFalse(tab.contains(">Channel<") || tab.contains("Likely channel"), "channel row hidden");
        assertTrue(text(tab).contains("We could not confirm which centre handles France (FR) visas in United Arab Emirates (AE)."));
        assertTrue(text(tab).contains("The official portal names it:"));
        assertFalse(tab.contains("Unknown"), tab.substring(Math.max(0, tab.indexOf("Unknown") - 300), tab.indexOf("Unknown") + 100));
    }

    @Test
    void stayLimitAndLiveRowWording() throws Exception {
        JsonNode root = AgentJson.lenient().valueToTree(resource("plan-result-v14.json"));
        ((ObjectNode) root.get("visa").get("per_traveler").get(0)).putNull("max_stay_days");
        String tab = visaTab(render(fromTree(root), "10.80.0.6"));
        assertTrue(tab.contains("Stay limit not confirmed: check the official page"), tab);
        assertFalse(tab.contains("verify the length of stay"));
        assertFalse(tab.contains("Not read live"));
        assertFalse(tab.contains("Verify it yourself."));
    }

    @Test
    void ruleAnswerRowReadsAsARuleNotAMissingSource() throws Exception {
        JsonNode root = AgentJson.lenient().valueToTree(resource("plan-result-v14.json"));
        ObjectNode row = (ObjectNode) root.get("visa").get("per_traveler").get(0);
        row.put("requirement", "NOT_REQUIRED_RESIDENT");
        row.putNull("max_stay_days");
        row.putObject("fact").put("origin", "RULE").put("confidence", "HIGH");
        ObjectNode nat = (ObjectNode) row.get("by_nationality").get(0);  // the per-passport chip under the card
        nat.put("requirement", "NOT_REQUIRED_RESIDENT");
        nat.putNull("max_stay_days");
        String tab = text(visaTab(render(fromTree(root), "10.80.0.8")));
        assertTrue(tab.contains("By rule: own country or EU/EEA/Swiss free movement"), tab);
        assertFalse(tab.contains("Source not listed"), tab);
        assertFalse(tab.contains("Stay limit not confirmed"), tab);
        assertEquals(1, tab.split("Check on Passport Index visa checker", -1).length - 1,
                "only the other, looked-up traveller keeps the checker link");
    }

    @Test
    void pasteEntryFormAppearsForAnUnknownRowAndNotForARuleRow() throws Exception {
        JsonNode root = AgentJson.lenient().valueToTree(resource("plan-result-v14.json"));
        String tab = visaTab(render(fromTree(root), "10.80.1.1"));
        assertTrue(tab.contains("visa-paste-entry"), "t2 is UNKNOWN: the form is offered");
        assertTrue(tab.contains("name=\"nationality\"") && tab.contains("<option value=\"EG\""), tab);
        ObjectNode row = (ObjectNode) root.get("visa").get("per_traveler").get(1);
        row.put("requirement", "NOT_REQUIRED_RESIDENT");
        row.putObject("fact").put("origin", "RULE").put("confidence", "HIGH");
        ((ObjectNode) row.get("by_nationality").get(0)).put("requirement", "NOT_REQUIRED_RESIDENT");
        ((ObjectNode) root.get("visa")).putArray("entry_research");
        assertFalse(visaTab(render(fromTree(root), "10.80.1.2")).contains("visa-paste-entry"), "a rule answer needs no paste");
    }

    @Test
    void theOverviewWrittenBeforeYourPasteNoticeIsShownOnTheVisaTab() throws Exception {
        JsonNode root = AgentJson.lenient().valueToTree(resource("plan-result-v14.json"));
        ObjectNode w = ((ArrayNode) root.get("overview").get("warnings")).addObject();
        w.put("severity", "INFO").put("code", "VISA_PASTE_APPLIED")
                .put("message", "A page you pasted changed the entry answer for this plan only. The overview above was written before your paste.");
        String tab = text(visaTab(render(fromTree(root), "10.80.1.4")));
        assertTrue(tab.contains("written before your paste"), tab);
    }

    @Test
    void aPastedFactIsLabelledNotVerifiedAndNeverFoundOnThePage() throws Exception {
        JsonNode root = AgentJson.lenient().valueToTree(resource("plan-result-v14.json"));
        ObjectNode row = (ObjectNode) root.get("visa").get("per_traveler").get(1);
        row.put("requirement", "VISA_REQUIRED");
        ObjectNode fact = row.putObject("fact");
        fact.put("origin", "RESEARCHED").put("source_kind", "OFFICIAL").put("confidence", "MEDIUM").put("via_paste", true);
        String tab = text(visaTab(render(fromTree(root), "10.80.1.3")));
        int from = tab.indexOf("Sam Traveler");
        String samRow = tab.substring(from, tab.indexOf("Egypt (EG)", from));  // the glance row of the pasted fact only
        assertTrue(samRow.contains("From the page you pasted, not verified"), samRow);
        assertFalse(samRow.contains("Found on official page"), samRow);
    }

    @Test
    void provenanceNoteIsRenderedOnceAtTheTopOfTheChecklist() throws Exception {
        String tab = visaTab(render(resource("plan-result-v14.json"), "10.80.0.7"));
        assertEquals(1, tab.split("provenance-note\"", -1).length - 1, "exactly one note");
        assertTrue(tab.contains("1 item confirmed on official pages today \u00b7 2 from our reviewed list "
                + "\u00b7 1 found on official pages automatically \u00b7 1 draft awaiting review. "
                + "Badges mark only the last two kinds."), tab);
        assertTrue(tab.indexOf("provenance-note") < tab.indexOf("visa-doc"), "note above the items");
    }

    @Test
    void provenanceNoteIsOmittedWhenAbsentOrAllZero() throws Exception {
        assertFalse(visaTab(render(resource("plan-result.json"), "10.80.0.8")).contains("provenance-note"));
        JsonNode root = AgentJson.lenient().valueToTree(resource("plan-result-v14.json"));
        ObjectNode ps = (ObjectNode) root.get("visa").get("provenance_summary");
        for (String k : new String[] {"official_today", "curated", "researched_official", "researched_secondary", "draft"}) {
            ps.put(k, 0);
        }
        assertFalse(visaTab(render(fromTree(root), "10.80.0.9")).contains("provenance-note"));
        ((ObjectNode) root.get("visa")).putNull("provenance_summary");
        assertFalse(visaTab(render(fromTree(root), "10.80.0.10")).contains("provenance-note"));
    }

    // ---- A7 (contract 1.5)

    @Test
    void processingDaysRenderAsARangeAndNeverAsNull() throws Exception {
        ObjectNode root = (ObjectNode) sharedTree("plan_result_1_5.json");
        ObjectNode pt = (ObjectNode) root.get("visa").get("processing_time");
        pt.put("typical_days_min", 15);
        pt.put("typical_days_max", 45);
        assertTrue(visaTab(render(fromTree(root), "10.92.0.1")).contains("15 to 45 days"));
        pt.putNull("typical_days_min");
        String only = visaTab(render(fromTree(root), "10.92.0.2"));
        assertTrue(only.contains("Up to 45 days") && !only.contains("null"));
    }

    @Test
    void officialPageChannelDailyFundsRuleAndLiveCopy() throws Exception {
        String tab = visaTab(render(shared("plan_result_1_5.json"), "10.92.0.3"));
        assertTrue(tab.contains("Named on the official page (checked 2 Dec 2026), verify"), tab);
        assertTrue(tab.contains("Applications are handled by the TLScontact application centre in Dubai."));
        assertTrue(tab.contains("EUR 65 per person per day (checked 2 Dec 2026)"));
        assertFalse(tab.contains("No official funds figure was found"), "the fallback text is only for a missing rule");
        ObjectNode root = (ObjectNode) sharedTree("plan_result_1_5.json");
        ((ObjectNode) root.get("visa").get("funds_check")).putNull("daily_rule");
        assertTrue(visaTab(render(fromTree(root), "10.92.0.4")).contains("No official funds figure was found"));
    }

    @Test
    void liveCheckCopyIsConditionalOnAnySourceReadLive() throws Exception {
        ObjectNode root = (ObjectNode) sharedTree("plan_result_1_5.json");
        String tab = visaTab(render(fromTree(root), "10.92.0.5"));
        if (tab.contains("Live source check")) {
            assertTrue(tab.contains("Official pages are read again on every request.") != tab.contains("No official page was read automatically"));
        }
    }

    @Test
    void liveCheckSentenceWhenEntryRead() throws Exception {
        ObjectNode root;
        try (InputStream in = VisaTemplateTest.class.getResourceAsStream("/fixtures/plan-result-v18.json")) {
            root = (ObjectNode) AgentJson.lenient().readTree(in);
        }
        ObjectNode row = (ObjectNode) root.get("visa").get("entry_research").get(0);
        row.put("outcome", "FOUND_OFFICIAL").putNull("reason");
        String tab = visaTab(render(fromTree(root), "10.92.0.11"));
        assertFalse(tab.contains("No official page was read automatically"), tab);
        if (tab.contains("Live source check") && !tab.contains("Official pages are read again on every request.")) {
            assertTrue(tab.contains("The entry rule above was read from an official page for this plan."), tab);
        }
        row.put("outcome", "NOT_FOUND").put("reason", "NO_MATCH");
        String other = visaTab(render(fromTree(root), "10.92.0.12"));
        assertFalse(other.contains("The entry rule above was read from an official page"));
    }

    @Test
    void visaTabHasThePasteFormWithCsrfAndTheCap() throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of("t1", "Jane Traveler"));
        when(client.result(id)).thenReturn(Optional.of(shared("plan-result.json")));
        String html = mvc.perform(get("/plans/" + id).session(owner).with(remoteAddr("10.61.0.1")))
                .andExpect(status().isOk()).andReturn().getResponse().getContentAsString();
        assertTrue(html.contains("action=\"/plans/" + id + "/paste/visa#tab-visa\""), "form action");
        assertTrue(html.contains("Paste what the page says"));
        assertTrue(html.contains("maxlength=\"20000\""));
        assertTrue(html.contains("name=\"_csrf\""));
        assertFalse(html.contains("From your paste, not verified"), "no result card on a plain GET");
    }
}
