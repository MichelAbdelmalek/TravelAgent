package com.travelagent.web.export;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.travelagent.web.client.AgentJson;
import com.travelagent.web.config.AppProperties;
import com.travelagent.web.contract.PlanResult;
import com.travelagent.web.security.LinkPolicy;
import java.io.IOException;
import java.io.InputStream;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

class MarkdownExporterTest {

    private final MarkdownExporter exporter =
            new MarkdownExporter(new LinkPolicy(new AppProperties.Links(List.of(), List.of(), List.of())));

    private static PlanResult load(String file) throws IOException {
        try (InputStream in = MarkdownExporterTest.class.getResourceAsStream("/fixtures/" + file)) {
            return AgentJson.lenient().readValue(in, PlanResult.class);
        }
    }

    private static String flightsSection(String md) {
        int a = md.indexOf("## Flights");
        int b = md.indexOf("\n## ", a + 5);
        return md.substring(a, b < 0 ? md.length() : b);
    }

    @Test
    void flightsSectionHasPicksTableAndUnverifiedMarkers() throws IOException {
        String flights = flightsSection(exporter.export(load("plan-result-flights.json"), Map.of()));

        assertTrue(flights.contains("### Picks"));
        assertTrue(flights.contains("**Cheapest:**") && flights.contains("**Best value:**")
                && flights.contains("**Most comfortable:**"));
        assertTrue(flights.contains("from USD 1,290 (seen up to USD 1,610) **Unverified**"), flights);
        assertTrue(flights.contains("from USD 1,180 **Unverified**"));
        assertTrue(flights.contains("| Option | Carriers | Via | Stops |"));
        assertTrue(flights.contains("No price found"));
        assertTrue(flights.contains("Comfort 88/100"));
        assertTrue(flights.contains("### Price sources (unverified)"));
        assertTrue(flights.contains("(https://www.emirates.com/fares/dxb-cdg)"));
        assertTrue(flights.contains("Prices come from public web pages and search snippets."));
        assertTrue(flights.contains("**Summary** (AI-written)"));
    }

    @Test
    void everyPricedTableRowIsMarkedUnverified() throws IOException {
        String flights = flightsSection(exporter.export(load("plan-result-flights.json"), Map.of()));
        List<String> rows = flights.lines().filter(l -> l.startsWith("| ") && l.contains("USD")).toList();
        assertTrue(rows.size() >= 2);
        for (String row : rows) {
            assertTrue(row.contains("**Unverified**"), row);
        }
    }

    @Test
    void maliciousFlightContentIsEscapedAndUnsafeUrlsDropped() throws IOException {
        String md = flightsSection(exporter.export(load("plan-result-flights-malicious.json"), Map.of()));
        assertFalse(md.toLowerCase().contains("javascript:"));
        assertFalse(md.contains("<script>"));
        assertFalse(md.contains("<img"));
        assertTrue(md.contains("\\<script\\>"));
    }

    @Test
    void oldPlanWithoutFlightExtrasStillExports() throws IOException {
        String md = exporter.export(load("plan-result.json"), Map.of());
        assertTrue(md.contains("## Flights"));
    }

    // ---- contract 1.2 labelling ----

    private static String section(String md, String heading) {
        int a = md.indexOf(heading);
        int b = md.indexOf("\n## ", a + 5);
        return md.substring(a, b < 0 ? md.length() : b);
    }

    @Test
    void aiDraftTabsCarryPrefixAndItemMarkers() throws IOException {
        String md = exporter.export(load("plan-result-v12.json"), Map.of());
        for (String h : new String[] {"## Hotels", "## Itinerary", "## Food"}) {
            assertTrue(section(md, h).contains("> AI-written, verify."), h);
        }
        assertTrue(section(md, "## Hotels").contains("- [AI] **Hotel Example Bastille"));
        assertTrue(section(md, "## Hotels").contains("[Check on Google Maps](https://www.google.com/maps/search/"));
        assertTrue(section(md, "## Itinerary").contains("- [AI] **Evening walk"));
        assertTrue(section(md, "## Food").contains("[AI] Example Vegetarian Bistro"));
        assertTrue(section(md, "## Food").contains("[Search the web](https://www.google.com/search?q=Example"));
        assertFalse(section(md, "## Hotels").contains("- [AI] **Hotel Example Marais"));
    }

    @Test
    void ruleBasedTabsHaveNoAiMarkers() throws IOException {
        String md = exporter.export(load("plan-result-flights.json"), Map.of());
        assertFalse(md.contains("[AI]"));
        assertFalse(md.contains("> AI-written, verify."));
    }

    @Test
    void incompleteBudgetIsMarkedAndRoughLinesFlagged() throws IOException {
        String budget = section(exporter.export(load("plan-result-v12.json"), Map.of()), "## Budget");
        assertTrue(budget.contains("> **INCOMPLETE:**"));
        assertTrue(budget.contains("**Not estimated:**"));
        assertTrue(budget.contains("- Local transport (no estimate was possible"));
        assertTrue(budget.contains("(rough estimate)"));
        assertTrue(budget.contains("(Incomplete, not a saving)"));
        assertFalse(budget.contains("(Under)"));
    }

    @Test
    void maliciousExampleIsEscapedInMarkdownAndHasNoJavascriptLinks() throws IOException {
        String md = exporter.export(load("plan-result-v12-malicious.json"), Map.of());
        assertFalse(java.util.regex.Pattern.compile("(?<!\\\\)\\]\\(javascript:", java.util.regex.Pattern.CASE_INSENSITIVE)
                .matcher(md).find(), "no javascript: link target");
        for (String h : new String[] {"## Hotels", "## Itinerary", "## Food"}) {
            assertFalse(section(md, h).toLowerCase().contains("javascript:"), h);
        }
        assertFalse(md.contains("<script>"));
        assertFalse(java.util.regex.Pattern.compile("(?<!\\\\)<img").matcher(md).find(), "unescaped <img");
        assertTrue(md.contains("\\<script\\>alert(7)\\</script\\>Hotel Example"));
    }

    @Test
    void oldContractJsonExportsWithoutErrors() throws IOException {
        String md = exporter.export(load("plan-result.json"), Map.of());
        assertTrue(md.contains("## Hotels"));
        assertFalse(md.contains("[AI]"));
    }

    // ---- contract 1.3 visa checklists ----

    private static final java.nio.file.Path SHARED = java.nio.file.Path.of("..", "contracts", "examples");

    private static PlanResult shared(String file) throws IOException {
        org.junit.jupiter.api.Assumptions.assumeTrue(java.nio.file.Files.isDirectory(SHARED), "contracts/examples not available");
        return AgentJson.lenient().readValue(SHARED.resolve(file).toFile(), PlanResult.class);
    }

    @Test
    void visaChecklistIsExportedPerTravelerAndGroupWithEmptyBoxes() throws IOException {
        String visa = section(exporter.export(shared("plan-result.json"), Map.of("t1", "Jane", "t2", "Sam")),
                "## Visa and entry requirements");
        assertTrue(visa.contains("#### Jane") && visa.contains("#### Sam") && visa.contains("#### All travelers"), visa);
        assertTrue(visa.contains("**Finances**") && visa.contains("**Insurance**"));
        assertTrue(visa.contains("- [ ] Bank statements (last 3 months) (REQUIRED) - source: eur-lex.europa.eu, checked 10 Nov 2026"), visa);
        assertTrue(visa.contains("- [ ] Travel medical insurance (EUR 30,000 minimum) (REQUIRED) - source: eur-lex.europa.eu, checked 10 Nov 2026"));
        // Sam (t2) does not need the t1-only insurance
        String sam = visa.substring(visa.indexOf("#### Sam"), visa.indexOf("#### All travelers"));
        assertFalse(sam.contains("Travel medical insurance"));
        assertTrue(sam.contains("(VERIFY)"));
    }

    @Test
    void visaExportHasGlanceTimelineTipsAndLabels() throws IOException {
        String visa = section(exporter.export(shared("plan-result.json"), Map.of("t1", "Jane", "t2", "Sam")),
                "## Visa and entry requirements");
        assertTrue(visa.contains("### Entry at a glance"));
        assertTrue(visa.contains("- **Sam:** Visa free, up to 90 days - Indicative: Passport Index dataset (MIT), last updated 1 Nov 2026"), visa);
        assertTrue(visa.contains("[Check on Passport Index visa checker (indicative, not official)](https://www.passportindex.org/travel-visa-checker/) **(unofficial site: verify)**"));
        assertTrue(visa.contains("### Visa timeline") && visa.contains("Earliest date you can apply"));
        assertTrue(visa.contains("### Make your file complete and consistent"));
        assertTrue(visa.contains("> AI-written, verify. Your pack is the form"));
        assertTrue(visa.contains("### Funds check") && visa.contains("Verify with the official source"));
        assertTrue(visa.contains("### Latest official notices"));
        assertTrue(visa.contains("Entry-type data: passport-index-dataset (MIT licence)"));
        assertFalse(visa.toLowerCase().contains("guarantee"));
    }

    @Test
    void maliciousVisaContentIsEscapedAndUnsafeLinksDropped() throws IOException {
        String md = exporter.export(shared("plan-result-malicious.json"), Map.of());
        String visa = section(md, "## Visa and entry requirements");
        assertFalse(visa.toLowerCase().contains("javascript:"));
        assertFalse(visa.toLowerCase().contains("data:text/html"));
        assertFalse(visa.contains("user:pass@"));
        assertFalse(java.util.regex.Pattern.compile("(?<!\\\\)<script").matcher(visa).find(), "unescaped <script");
        assertFalse(java.util.regex.Pattern.compile("(?<!\\\\)<img").matcher(visa).find(), "unescaped <img");
        assertTrue(visa.contains("\\<script\\>"));
        assertFalse(visa.contains("](https://www.passportindex.org"), "forged checker link dropped");
    }

    @Test
    void olderVisaJsonStillExportsWithAnUnverifiedMarker() throws IOException {
        String visa = section(exporter.export(load("plan-result.json"), Map.of()), "## Visa and entry requirements");
        assertTrue(visa.contains("- [ ] "), visa);
        assertTrue(visa.contains("source: none recorded (unverified)"));
    }
}
