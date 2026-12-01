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
        assertTrue(row.contains("Not determined"));
        assertTrue(row.contains("Not determined, verify at the official source"));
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
        assertTrue(tab.contains("No source recorded"), "old items without a fact say so");
        assertTrue(tab.contains("unverified, check the source"));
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
        assertEquals("Not determined", VisaView.classify("UNKNOWN").label());
        assertEquals("Not determined", VisaView.classify(null).label());
        assertEquals("Not determined", VisaView.classify("<script>").label());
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
}
