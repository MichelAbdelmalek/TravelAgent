package com.travelagent.web.export;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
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
    void entryCheckTableHasReasonAndSource() throws IOException {
        String md = exporter.export(load("plan-result-v111.json"), Map.of());
        assertTrue(md.contains("### Entry check"), md);
        assertTrue(md.contains("| Passport | Result | Reason | Checked | Source |"));
        assertTrue(md.contains("Robots disallowed"), "reason column");
        assertTrue(md.contains("Start here:"), "start link");
        assertTrue(md.contains("### Where and how to apply"));
        assertTrue(md.contains("Service fee: A VFS service fee applies"), md);
        assertTrue(md.contains("Not stated on the official page: lead time, biometrics"), md);
    }

    @Test
    void eventItemAndAutomaticCheckAreExported() throws IOException {
        String md = exporter.export(load("plan-result-v18.json"), Map.of());
        assertTrue(md.contains("_Automatic check: page did not state the rule_"), md);
        assertTrue(md.contains("**Example festival days**") && md.contains("_(Event)_"), md);
        assertTrue(md.contains("Organiser's page:") && md.contains("example.org/events"), md);
        assertFalse(md.toLowerCase().contains("distance-based floor"));
        assertTrue(md.contains("USD 1,290 to 1,610") || md.contains("USD 1,290"), "figure present");
    }

    @Test
    void flightsSectionHasPicksTableAndUnverifiedMarkers() throws IOException {
        String flights = flightsSection(exporter.export(load("plan-result-flights.json"), Map.of()));

        assertTrue(flights.contains("### Picks"));
        assertTrue(flights.contains("**Cheapest:**") && flights.contains("**Best value:**")
                && flights.contains("**Most comfortable:**"));
        assertTrue(flights.contains("from USD 1,290 (typical upper (75th pct) USD 1,610) **Unverified**"), flights);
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
        assertTrue(visa.contains("- [ ] Bank statements (last 3 months) (REQUIRED) - source: eur-lex.europa.eu, from our reviewed list, checked 10 Nov 2026"), visa);
        assertTrue(visa.contains("- [ ] Travel medical insurance (EUR 30,000 minimum) (REQUIRED) - source: eur-lex.europa.eu, from our reviewed list, checked 10 Nov 2026"));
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
    void olderVisaJsonStillExportsWithANotListedSource() throws IOException {
        String visa = section(exporter.export(load("plan-result.json"), Map.of()), "## Visa and entry requirements");
        assertTrue(visa.contains("- [ ] "), visa);
        assertTrue(visa.contains("source: not listed"));
        assertFalse(visa.contains("none recorded"));
    }

    @Test
    void v14ExportUsesTheNewWordingAndIsNullTolerant() throws IOException {
        String md = exporter.export(load("plan-result-v14.json"), Map.of("t1", "Jane", "t2", "Sam"));
        String visa = section(md, "## Visa and entry requirements");
        assertTrue(visa.contains("We could not confirm the entry rule for Egypt (EG) passport holders visiting France (FR)."), visa);
        assertTrue(visa.contains("Check it here: [France-Visas official portal](https://france-visas.gouv.fr/)"), visa);
        assertFalse(visa.contains("Not determined"));
        assertTrue(visa.contains("1 item confirmed on official pages today \u00b7 2 from our reviewed list"), visa);
        assertTrue(visa.contains("(Found on official page 2 Dec 2026)"), visa);
        assertTrue(visa.contains("(draft, awaiting review)"));
        assertTrue(visa.contains("(Researched (unverified))"), visa);

        String hotels = section(md, "## Hotels");
        assertTrue(hotels.contains("Found on OpenStreetMap 2 Dec 2026"), hotels);
        assertTrue(hotels.contains("Could not be confirmed on OpenStreetMap or an official site, please check before you go"));
        assertTrue(hotels.contains("\u00a9 OpenStreetMap contributors (ODbL)"));
        assertTrue(hotels.contains("cannot be verified for free"));

        String it = section(md, "## Itinerary");
        assertTrue(it.contains("Lunch: Example Lebanese Kitchen, about 8 min walk from Stroll through Place des Vosges (straight-line estimate)"), it);
        assertFalse(it.contains("Dinner: No researched restaurant"), it);
        assertTrue(it.contains("On 1 day(s) no researched restaurant is within walking distance of the plan; see the dining tab."), it);

        String food = section(md, "## Food");
        assertTrue(food.contains("Price not listed"));
        assertTrue(food.contains("Diet evidence: OSM: diet:vegan=yes"), food);
        assertTrue(food.contains("From the restaurant's menu page (2 Dec 2026)"));
        assertTrue(food.contains("What reviewers say:") && food.contains("Friendly staff"));

        String budget = section(md, "## Budget");
        assertTrue(budget.contains("Ways to close the gap (rough planning figures)"), budget);
    }

    @Test
    void v14HostileFieldsAreEscapedInTheExport() throws IOException {
        String md = exporter.export(load("plan-result-v14-malicious.json"), Map.of());
        assertFalse(java.util.regex.Pattern.compile("(?<!\\\\)<script").matcher(md).find(), "unescaped <script");
        assertFalse(java.util.regex.Pattern.compile("(?<!\\\\)<img").matcher(md).find(), "unescaped <img");
        assertFalse(md.toLowerCase().contains("javascript:"));
    }

    @Test
    void olderJsonExportsWithoutNewFields() throws IOException {
        for (String f : new String[] {"plan-result.json", "plan-result-v12.json", "plan-result-flights.json"}) {
            String md = exporter.export(load(f), Map.of());
            assertFalse(md.contains("OpenStreetMap"), f);
            assertFalse(md.contains("null"), f);
        }
    }

    @Test
    void budgetHasAsPlannedAndLeanTablesTradeOffsAndTheMinimum() throws Exception {
        PlanResult plan;
        try (InputStream in = java.nio.file.Files.newInputStream(java.nio.file.Path.of("..", "contracts", "examples", "plan_result_1_5.json"))) {
            plan = AgentJson.lenient().readValue(in, PlanResult.class);
        }
        String md = exporter.export(plan, Map.of());
        int a = md.indexOf("## Budget");
        int b = md.indexOf("\n## ", a + 5);
        String budget = md.substring(a, b < 0 ? md.length() : b);
        assertTrue(budget.indexOf("### As planned") > 0 && budget.indexOf("### Lean version") > budget.indexOf("### As planned"), budget);
        assertTrue(budget.contains("Your budget of USD 3,000 covers 54% of this plan as written"));
        assertTrue(budget.contains("| Category | Description | Amount | Basis | In budget |"));
        assertTrue(budget.contains("**What changes:**") && budget.contains("Dorm bed instead of a hotel room"));
        assertTrue(budget.contains("Even the lean version costs about USD 3,318"));
        assertTrue(budget.contains("**Realistic minimum for these dates:** USD 3,317.8") || budget.contains("**Realistic minimum for these dates:**"));
        assertTrue(budget.contains("- **Over budget by:** USD 2,514.43"), budget);
        assertFalse(budget.contains("-2,514"));
    }

    private static PlanResult picksPlan() throws IOException {
        JsonNode root = AgentJson.lenient().valueToTree(load("plan-result-fare-picks.json"));
        ObjectNode p = (ObjectNode) root.get("flights").get("fare_picks").get(0);
        ((ObjectNode) p.get("price_per_person")).put("amount", 412);
        p.putNull("seen_at");
        p.putNull("inbound");
        ObjectNode out = (ObjectNode) p.get("outbound");
        out.putArray("carrier_names").add("Turkish Airlines");
        out.put("stops", 1);
        out.put("depart_at_local", "2027-05-12T08:35");
        out.putNull("arrive_at_local");
        return AgentJson.lenient().treeToValue(root, PlanResult.class);
    }

    @Test
    void markdown_lists_picks_without_links() throws IOException {
        String md = exporter.export(picksPlan(), Map.of());
        String flights = flightsSection(md);
        assertTrue(flights.contains("### Flight picks\n"), flights);
        assertTrue(flights.contains("- **Best balance, Non-stop**: USD 412 per person, Turkish Airlines, BEY to BER, "
                + "1 stop, depart 2027-05-12 08:35, arrive not stated. Aviasales (cached price). "
                + "Cached price, may have changed.\n"), flights);
        assertTrue(flights.contains("We may earn a commission when you book through these links."), flights);
        assertTrue(flights.indexOf("### Flight picks") < flights.indexOf("### Picks"), "before the existing picks");
        assertFalse(md.contains("aviasales.com"), md);
        String block = flights.substring(flights.indexOf("### Flight picks"), flights.indexOf("### Picks"));
        assertFalse(block.contains("Book") || block.contains("http"), block);
    }

    @Test
    void markdown_without_picks_unchanged() throws IOException {
        String flights = flightsSection(exporter.export(load("plan-result-flights.json"), Map.of()));
        assertFalse(flights.contains("Flight picks"));
        assertFalse(flights.contains("commission"));
        assertTrue(flights.contains("### Picks"));
    }

    @Test
    void markdown_duffel_picks_have_no_book_entry_or_link() throws IOException {
        String flights = flightsSection(exporter.export(load("plan-result-fare-picks-duffel.json"), Map.of()));
        String block = flights.substring(flights.indexOf("### Flight picks"), flights.indexOf("### Picks"));
        assertTrue(block.contains("Duffel (checked live)") && block.contains("Checked live"), block);
        assertFalse(block.contains("Book") || block.contains("http") || block.contains("/book"), block);
    }

    @Test
    void flightChoicesAreExportedAsTableRowsWithoutBookLinks() throws IOException {
        String flights = flightsSection(exporter.export(load("plan-result-flight-choices.json"), Map.of()));
        assertTrue(flights.contains("We could not tell which airport you leave from"), flights);
        assertTrue(flights.contains("| Airport | Price per person |"), flights);
        assertTrue(flights.contains("| BER, Berlin |") && flights.contains("| MUC, Munich |")
                && flights.contains("| FRA, Frankfurt |"), flights);
        assertTrue(flights.contains("Cheapest") && flights.contains("Fewest stops"), flights);
        assertTrue(flights.contains("USD 410 per person"), flights);
        assertTrue(flights.indexOf("We could not tell") < flights.indexOf("### Flight picks"), "notice first");
        assertTrue(flights.indexOf("### Flight picks") < flights.indexOf("| Airport |"));
        String table = flights.substring(flights.indexOf("| Airport |"));
        table = table.substring(0, table.indexOf("\n\n"));
        assertFalse(table.contains("http"), table);
    }

    @Test
    void nearby_choice_says_different_dates() throws IOException {
        String flights = flightsSection(exporter.export(load("plan-result-flight-choices.json"), Map.of()));
        assertTrue(flights.contains("| HAM, Hamburg, Different dates |"), flights);
        assertTrue(flights.split("Different dates", -1).length - 1 == 1, flights);
        String table = flights.substring(flights.indexOf("| Airport |"));
        table = table.substring(0, table.indexOf("\n\n"));
        assertFalse(table.contains("http") || table.contains("Book"), table);
    }

    @Test
    void flightChoicesNoticeIsEscapedInMarkdown() throws IOException {
        JsonNode root = AgentJson.lenient().valueToTree(load("plan-result-flight-choices.json"));
        ((ObjectNode) root.get("flights").get("flight_notice")).put("text", "a | b <script>x</script> [l](http://e.example)");
        PlanResult p = AgentJson.lenient().treeToValue(root, PlanResult.class);
        String flights = flightsSection(exporter.export(p, Map.of()));
        assertFalse(flights.contains("<script>"), flights);
        assertFalse(flights.contains("[l](http://e.example)"), flights);
    }

    private static PlanResult example(java.util.function.Consumer<com.fasterxml.jackson.databind.node.ObjectNode> edit)
            throws IOException {
        var root = (com.fasterxml.jackson.databind.node.ObjectNode) AgentJson.lenient()
                .readTree(java.nio.file.Path.of("..", "contracts", "examples", "plan_result_1_23.json").toFile());
        edit.accept(root);
        return AgentJson.lenient().treeToValue(root, PlanResult.class);
    }

    @Test
    void markdownHasAttribution() throws IOException {
        String md = exporter.export(example(r -> { }), Map.of());
        assertTrue(md.contains("Summarized with Gemini"), md);
        assertTrue(md.contains("[Read reviews on Google Maps](https://www.google.com/maps/"), md);
        assertTrue(md.contains("[Report this summary](https://www.google.com/maps/"), md);
        assertTrue(md.contains("Data from Google Maps"), md);
        assertTrue(md.contains("## Places to visit"), md);
        assertTrue(md.contains("Hidden gems"), md);
        assertTrue(md.contains("Real hotels from Google"), md);
    }

    @Test
    void markdownGoogleHotelHasBookingLink() throws IOException {
        String md = exporter.export(example(r -> { }), Map.of());
        assertTrue(md.contains("](https://www.booking.com/"), md);
    }

    @Test
    void markdownEscapesReviewText() throws IOException {
        String md = exporter.export(example(r -> {
            var g = (com.fasterxml.jackson.databind.node.ObjectNode) r.get("hotels").get("city_stays").get(0)
                    .get("google_hotels").get(0).get("google");
            ((com.fasterxml.jackson.databind.node.ObjectNode) g.get("excerpts").get(0))
                    .put("text", "<script>alert(1)</script>");
            ((com.fasterxml.jackson.databind.node.ObjectNode) g.get("review_summary"))
                    .put("text", "<script>alert(2)</script>");
        }), Map.of());
        assertFalse(md.contains("<script>"), md);
        assertTrue(md.contains("\\<script\\>alert(1)"), md);
    }

    @Test
    void markdownOffPolicyLinkAndFlagOff() throws IOException {
        String md = exporter.export(example(r -> ((com.fasterxml.jackson.databind.node.ObjectNode) r.get("hotels")
                .get("city_stays").get(0).get("google_hotels").get(0).get("google").get("review_summary")
                .get("reviews_link")).put("url", "https://evil.example/r")), Map.of());
        assertFalse(md.contains("evil.example"), md);
        String off = exporter.export(PlanResultLoader.v122(), Map.of());
        for (String s : new String[] {"Real hotels from Google", "Places to visit", "Data from Google Maps",
                "Summarized with Gemini"}) {
            assertFalse(off.contains(s), s);
        }
    }

    private static final class PlanResultLoader {
        static PlanResult v122() throws IOException {
            return AgentJson.lenient().readValue(
                    java.nio.file.Path.of("..", "contracts", "examples", "plan_result_1_22.json").toFile(),
                    PlanResult.class);
        }
    }
}
