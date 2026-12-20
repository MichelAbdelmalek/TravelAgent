package com.travelagent.web.view;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.travelagent.web.AbstractWebTest;
import com.travelagent.web.client.AgentJson;
import com.travelagent.web.contract.PlanResult;
import java.io.InputStream;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.mock.web.MockHttpSession;

/** Renders the Flights tab (contract 1.1) through the real Thymeleaf pipeline. */
class FlightsTemplateTest extends AbstractWebTest {

    @Autowired
    private LinkHelper links;
    @Autowired
    private Fmt fmt;

    private String render(PlanResult plan, String ip) throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of("t1", "Jane Traveler"));
        when(client.result(id)).thenReturn(Optional.of(plan));
        return mvc.perform(get("/plans/" + id).session(owner).with(remoteAddr(ip)))
                .andExpect(status().isOk()).andReturn().getResponse().getContentAsString();
    }

    private static String flightsTab(String html) {
        int a = html.indexOf("id=\"tab-flights\"");
        int b = html.indexOf("id=\"tab-hotels\"");
        assertTrue(a > 0 && b > a, "flights tab not found");
        return html.substring(a, b);
    }

    private static int count(String haystack, String needle) {
        int n = 0;
        for (int i = haystack.indexOf(needle); i >= 0; i = haystack.indexOf(needle, i + needle.length())) {
            n++;
        }
        return n;
    }

    /** The shared 1.1 example with the picks replaced by a mutation of the JSON tree. */
    private static PlanResult withPicks(String cheapest, String best, String comfortable) throws Exception {
        try (InputStream in = FlightsTemplateTest.class.getResourceAsStream("/fixtures/plan-result-flights.json")) {
            JsonNode root = AgentJson.lenient().readTree(in);
            ObjectNode picks = (ObjectNode) root.get("flights").get("picks");
            picks.put("cheapest_id", cheapest);
            picks.put("best_value_id", best);
            picks.put("most_comfortable_id", comfortable);
            return AgentJson.lenient().treeToValue(root, PlanResult.class);
        }
    }

    @Test
    void nullDestinationIataShowsTheFirstStayCityNotAnEmptyCode() throws Exception {
        JsonNode root = AgentJson.lenient().valueToTree(fixture("plan-result-flights.json"));
        ((ObjectNode) root.get("flights").get("search_params")).putNull("destination_iata");
        String city = root.get("hotels").get("city_stays").get(0).get("city").asText();
        String tab = flightsTab(render(AgentJson.lenient().treeToValue(root, PlanResult.class), "10.60.0.40"));
        assertTrue(tab.contains(city), "the first stay city replaces the missing code");
        assertFalse(tab.matches("(?s).*\\bto\\s*(<[^>]*>\\s*)*</?(span|div)[^>]*>\\s*</span>.*"), "no empty code after 'to'");
        assertFalse(tab.contains("class=\"ta-code\"></span>") || tab.contains("class=\"ta-code\"> </span>"));
    }

    @Test
    void rendersThreePickCardsWithBadgesAndScores() throws Exception {
        String tab = flightsTab(render(fixture("plan-result-flights.json"), "10.60.0.1"));

        assertEquals(3, count(tab, "flight-pick\""));
        assertTrue(tab.contains("data-pick=\"CHEAPEST\"") && tab.contains("data-pick=\"BEST_VALUE\"")
                && tab.contains("data-pick=\"MOST_COMFORTABLE\""));
        assertTrue(tab.contains("col-12 col-md-4"), "cards stack on mobile");
        assertTrue(tab.contains("Prices seen on the web, unverified"));
        assertTrue(tab.contains("Checked 4 searches and 3 pages"));
        assertTrue(tab.contains("15 Jan 2027 10:00 UTC"));
        assertTrue(tab.contains("Comfort 88/100"));
        assertTrue(tab.matches("(?s).*role=\"progressbar\"[^>]*aria-valuenow=\"88\".*"), "progress bar carries the number");
        assertTrue(tab.contains("Value 84/100"));
        assertTrue(tab.contains("Range from 2 sources"));
        assertTrue(tab.contains("from USD 1,290"), "range is shown as 'from X'");
        assertTrue(tab.contains("typical upper (75th pct) USD 1,610"));
        assertTrue(tab.contains("Overnight layover: Not stated"), "null facts say not stated");
        assertTrue(tab.contains("Summary") && tab.contains("AI-written"));
        assertTrue(tab.contains("Prices come from public web pages and search snippets. They are not live quotes "
                + "and may be outdated or wrong. Confirm on the airline or booking site."));
        assertTrue(tab.contains("Route info: Wikipedia (CC BY-SA 4.0)") || !tab.contains("Wikipedia"));
        assertTrue(tab.contains("Distance about 5,250 km"));
        assertTrue(tab.contains("Check airlines directly"));
        assertTrue(tab.contains("Compare on all engines"));
    }

    @Test
    void everyPricedOptionIsBadgedUnverifiedAndNeverShownAsAQuote() throws Exception {
        String tab = flightsTab(render(fixture("plan-result-flights.json"), "10.60.0.2"));
        String table = tab.substring(tab.indexOf("flight-table"), tab.indexOf("</table>"));
        // f1 (range badge + Unverified), f2 (Unverified), f3 (no price found)
        assertTrue(count(table, ">Unverified<") >= 2, table);
        assertTrue(table.contains("No price found"));
        assertFalse(tab.contains(">Quoted<"));
    }

    @Test
    void comparisonTableIsSortedByValueScoreNullsLastAndIsResponsive() throws Exception {
        String tab = flightsTab(render(fixture("plan-result-flights.json"), "10.60.0.3"));
        assertTrue(tab.contains("table-responsive"));
        String table = tab.substring(tab.indexOf("flight-table"), tab.indexOf("</table>"));
        assertEquals(3, count(table, "class=\"flight-row\""));
        int best = table.indexOf("from USD 1,290");
        int second = table.indexOf("from USD 1,180");
        int none = table.indexOf("No price found");
        assertTrue(best > 0 && best < second && second < none, "value 84, value 70, value null");
    }

    @Test
    void priceSourcesAreListedWithOutlierAndHardenedLinks() throws Exception {
        String tab = flightsTab(render(fixture("plan-result-flights.json"), "10.60.0.4"));
        assertTrue(tab.contains("<details"));
        assertTrue(tab.contains("https://www.emirates.com/fares/dxb-cdg"));
        assertTrue(tab.contains("Return from USD 1,290 per person"));
        Matcher m = Pattern.compile("<a\\s[^>]*href=\"https?://[^\"]*\"[^>]*>").matcher(tab);
        int n = 0;
        while (m.find()) {
            assertTrue(m.group().contains("rel=\"noopener noreferrer nofollow\""), m.group());
            n++;
        }
        assertTrue(n > 3);
    }

    @Test
    void nullPickIdsShowExplicitNoneStates() throws Exception {
        String tab = flightsTab(render(withPicks(null, null, null), "10.60.0.5"));
        assertEquals(3, count(tab, "flight-pick\""));
        assertTrue(tab.contains("no cheapest pick"));
        assertTrue(tab.contains("Not enough price data to rank value."));
        assertTrue(tab.contains("No option could be rated for comfort."));
    }

    @Test
    void optionWithoutPriceShowsNoPriceFoundInPickCard() throws Exception {
        String tab = flightsTab(render(withPicks("f3", "f3", "f3"), "10.60.0.6"));
        String picks = tab.substring(tab.indexOf("flight-picks"), tab.indexOf("flight-summary"));
        assertEquals(6, count(picks, "No price found"), "price text and badge on each of the three cards");
    }

    @Test
    void optionsThatViolatePreferencesAreNeverPicks() {
        PlanResult plan = fixture("plan-result-flights.json");
        var f = plan.flights();
        var o = f.options().get(0);
        var bad = new PlanResult.FlightOption(o.id(), o.label(), o.price(), o.priceScope(), o.totalDurationMinutes(),
                o.stops(), o.outbound(), o.inbound(), o.bookingLinks(), o.notes(), o.priceIsIndicative(), o.kind(),
                o.carriers(), o.viaIata(), o.durationIsEstimated(), o.longestLayoverMinutes(), o.overnightLayover(),
                o.redEye(), o.selfTransfer(), o.airportChange(), o.checkedBagsIncluded(), o.cabinBagIncluded(),
                o.labels(), o.priceBasis(), o.priceLow(), o.priceHigh(), o.priceMaxSeen(), o.priceFigure(), o.priceObservations(), o.priceScore(),
                o.durationScore(), o.comfortScore(), o.valueScore(), o.comfortConfidence(), o.reasons(), o.missing(),
                List.of("max_stops"), o.figureBasis(), o.returnStops(), o.figureLow(), o.stopsBasis(), o.priceMedian(), o.observationCount(),
                o.arrivalIata(), o.departureIata());
        var section = new PlanResult.FlightSection(f.dataSource(), f.searchParams(), List.of(bad), f.searchLinks(),
                f.tips(), new PlanResult.FlightPicks("f1", "f1", "f1"), f.picksSummary(), f.airlineLinks(),
                f.research(), f.scoring(), f.routeFacts(), f.openJawSuggestion(), f.routeInfo(), f.airportComparison(), f.farePicks(), f.fareSearch(), f.flightChoices(), f.flightNotice(), f.chosenFlightId());
        FlightView v = FlightView.of(section, links, fmt, false);
        assertEquals(3, v.picks().size());
        v.picks().forEach(p -> {
            assertNull(p.row());
            assertNotNull(p.noneText());
        });
    }

    @Test
    void oldContractOneZeroPlanStillRenders() throws Exception {
        String tab = flightsTab(render(fixture("plan-result.json"), "10.60.0.7"));
        assertTrue(tab.contains("Compare options"));
        assertFalse(tab.contains("flight-picks"), "no picks object, no pick row");
        assertTrue(tab.contains("Search links only") || tab.contains("Prices seen on the web, unverified")
                || tab.contains("Live Amadeus test data"));
    }

    @Test
    void maliciousExampleIsEscapedAndJavascriptUrlsAreDropped() throws Exception {
        String html = render(fixture("plan-result-flights-malicious.json"), "10.60.0.8");
        String tab = flightsTab(html);

        assertFalse(html.contains("<script>alert"), "script tag must be escaped");
        assertFalse(html.toLowerCase().contains("javascript:"));
        assertFalse(html.contains("<img src=x"));
        assertFalse(html.contains("<b onmouseover"));
        assertTrue(tab.contains("&lt;script&gt;alert("), "context/carrier/summary text is escaped, not removed");
        assertTrue(tab.contains("Source link not available"), "javascript: source is not a link");
        assertTrue(tab.contains("Unverified"));
        assertFalse(tab.contains("evil.example"), "an invalid link must not leak its claimed domain");
    }

    @Test
    void noInlineScriptOrStyleInFlightsTab() throws Exception {
        String tab = flightsTab(render(fixture("plan-result-flights.json"), "10.60.0.9"));
        assertFalse(tab.contains("<script"));
        assertFalse(tab.contains(" style=\""));
        assertFalse(tab.contains(" onclick="));
    }

    @Test
    void missingFactsUseHonestWordingAndNeverTheWordUnknown() throws Exception {
        JsonNode root = AgentJson.lenient().valueToTree(fixture("plan-result-flights.json"));
        for (JsonNode o : root.get("flights").get("options")) {
            ObjectNode on = (ObjectNode) o;
            on.putNull("stops");
            on.putNull("checked_bags_included");
            on.putNull("cabin_bag_included");
            on.putNull("comfort_score");
            on.putNull("value_score");
            on.putNull("longest_layover_minutes");
        }
        String tab = flightsTab(render(AgentJson.lenient().treeToValue(root, PlanResult.class), "10.60.0.20"));
        assertTrue(tab.contains("Stops not stated in the price source"), tab);
        assertTrue(tab.contains("Bags: not stated, check the fare rules"));
        assertTrue(tab.contains("Not scored (missing data)"));
        assertTrue(tab.contains("Layover not stated"));
        String checked = tab.replace("Fare rules unknown.", ""); // agent-written text, not ours
        int u = checked.toLowerCase().indexOf("unknown");
        assertFalse(u >= 0, u < 0 ? "" : checked.substring(Math.max(0, u - 200), u + 80));
    }

    @Test
    void flightViewWordingConstants() {
        assertEquals("Stops not stated in the price source", FlightView.STOPS_NOT_STATED);
        assertEquals("Not scored (missing data)", FlightView.NOT_SCORED);
    }

    @Test
    void routeMinimumObservationsAreBadgedAsAnyDateTeaserPrices() throws Exception {
        com.fasterxml.jackson.databind.node.ObjectNode root = (com.fasterxml.jackson.databind.node.ObjectNode) com.travelagent.web.client.AgentJson.lenient()
                .readTree(java.nio.file.Files.readAllBytes(java.nio.file.Path.of("..", "contracts", "examples", "plan_result_1_5.json")));
        FlightView v = FlightView.of(com.travelagent.web.client.AgentJson.lenient().treeToValue(root, PlanResult.class).flights(),
                links, fmt, false);
        var obs = v.rows().get(0).observations();
        assertTrue(obs.stream().anyMatch(FlightView.Obs::routeMinimum));
        assertTrue(v.rows().get(0).priceRange().startsWith("typical upper (75th pct) USD 1,610"), v.rows().get(0).priceRange());
        assertTrue(v.rows().get(0).priceRange().contains("max seen") == false, "max seen is only added when it exceeds the 75th pct");
    }

    @Test
    void headlineIsTheFigureWithItsBasisAndOpenJawNeverClaimsNonstopBothWays() throws Exception {
        try (InputStream in = FlightsTemplateTest.class.getResourceAsStream("/fixtures/plan-result-flights.json")) {
            JsonNode root = AgentJson.lenient().readTree(in);
            ObjectNode f = (ObjectNode) root.get("flights");
            f.put("open_jaw_suggestion", "Suggestion: an open-jaw ticket (into Paris, home from Nice) avoids going back to Paris. Not priced or checked.");
            ObjectNode o = (ObjectNode) f.get("options").get(0);
            o.putObject("price_figure").put("amount", 560).put("currency", "USD");
            o.put("figure_basis", "FLOOR");
            o.putNull("return_stops");
            o.put("label", "OTHER");
            o.putArray("labels");
            PlanResult plan = AgentJson.lenient().treeToValue(root, PlanResult.class);
            String tab = flightsTab(render(plan, "10.60.0.31"));
            assertTrue(tab.contains("USD 560"), "the figure is the headline");
            assertTrue(tab.contains("Estimate (distance-based)"));
            assertFalse(tab.toLowerCase().contains("floor"), "no 'floor' word on the flights tab");
            assertTrue(tab.contains("Outbound non-stop; return not checked"));
            assertTrue(tab.contains("Other carrier"));
            assertTrue(tab.contains("Suggestion: an open-jaw ticket"));
            assertFalse(tab.contains("Alternative dates"));
            assertFalse(tab.contains(">f1<"), "internal option ids are never printed");
        }
    }

    @Test
    void observedBasisKeepsTheRangeLines() throws Exception {
        try (InputStream in = FlightsTemplateTest.class.getResourceAsStream("/fixtures/plan-result-flights.json")) {
            JsonNode root = AgentJson.lenient().readTree(in);
            ObjectNode o = (ObjectNode) root.get("flights").get("options").get(0);
            o.putObject("price_figure").put("amount", 1610).put("currency", "USD");
            o.put("figure_basis", "OBSERVED");
            String tab = flightsTab(render(AgentJson.lenient().treeToValue(root, PlanResult.class), "10.60.0.32"));
            assertTrue(tab.contains("Unverified prices seen online"));
            assertTrue(tab.contains("typical upper (75th pct) USD 1,610"));
        }
    }

    @Test
    void floorFigureWithALowEndShowsTheRangeAndTheCaveat() throws Exception {
        try (InputStream in = FlightsTemplateTest.class.getResourceAsStream("/fixtures/plan-result-flights.json")) {
            JsonNode root = AgentJson.lenient().readTree(in);
            ObjectNode o = (ObjectNode) root.get("flights").get("options").get(0);
            o.putObject("price_figure").put("amount", 680.41).put("currency", "USD");
            o.putObject("figure_low").put("amount", 341.55).put("currency", "USD");
            o.put("figure_basis", "FLOOR");
            String tab = flightsTab(render(AgentJson.lenient().treeToValue(root, PlanResult.class), "10.60.0.35"));
            String card = cardOf(tab, "USD 342 to 680");
            assertTrue(card.contains("USD 342 to 680"), card);
            assertTrue(card.contains("Low end: lowest round-trip teaser seen"), card);
            assertTrue(card.contains("not a dated fare"), card);
            assertFalse(tab.toLowerCase().contains("floor"), "no 'floor' word");
            // a low end that is not below the figure is never shown as a range
            o.putObject("figure_low").put("amount", 700).put("currency", "USD");
            String sameTab = flightsTab(render(AgentJson.lenient().treeToValue(root, PlanResult.class), "10.60.0.36"));
            assertTrue(sameTab.contains("USD 680.41"), "the figure alone");
            assertFalse(sameTab.contains(" to 680"), "no range when the low end is not below the figure");
        }
    }

    @Test
    void floorFigureNeverSaysSeenOnUnderTheFigure() throws Exception {
        try (InputStream in = FlightsTemplateTest.class.getResourceAsStream("/fixtures/plan-result-flights.json")) {
            JsonNode root = AgentJson.lenient().readTree(in);
            ObjectNode o = (ObjectNode) root.get("flights").get("options").get(0);
            o.putObject("price_figure").put("amount", 560).put("currency", "USD");
            o.put("figure_basis", "FLOOR");
            String tab = flightsTab(render(AgentJson.lenient().treeToValue(root, PlanResult.class), "10.60.0.33"));
            String card = cardOf(tab);
            assertFalse(card.contains("Seen on"), "a floor was not seen on a site: " + card);
            assertTrue(card.contains("Distance estimate; teaser prices seen on emirates.com"), card);
            assertFalse(card.contains("USD 560 to"), "no range without figure_low: " + card);
            assertFalse(card.contains("Low end:"), card);
            // without any observation there is no source line at all
            o.putArray("price_observations");
            String bare = cardOf(flightsTab(render(AgentJson.lenient().treeToValue(root, PlanResult.class), "10.60.0.34")));
            assertFalse(bare.contains("Seen on"));
            assertFalse(bare.contains("teaser prices seen on"));
        }
    }

    @Test
    void a16EvidenceAirportComparisonRouteInfoAndNoWikipedia() throws Exception {
        try (InputStream in = FlightsTemplateTest.class.getResourceAsStream("/fixtures/plan-result-flights.json")) {
            JsonNode root = AgentJson.lenient().readTree(in);
            ObjectNode fl = (ObjectNode) root.get("flights");
            ObjectNode o = (ObjectNode) fl.get("options").get(0);
            o.put("observation_count", 4).put("stops_basis", "UNKNOWN");
            o.putObject("price_median").put("amount", 300).put("currency", "USD");
            ObjectNode row = fl.putArray("airport_comparison").addObject();
            row.put("iata", "CHQ").put("name", "Chania").put("observation_count", 2).put("nonstop_stated", false);
            row.putObject("low").put("amount", 250).put("currency", "USD");
            row.putArray("source_domains").add("example.com");
            ObjectNode ri = fl.putArray("route_info").addObject();
            ri.put("kind", "NONSTOP_STATED").put("carrier", "Aegean").put("airport_iata", "HER").put("origin_kind", "OFFICIAL_PAGE");
            ObjectNode skipped = fl.with("research");
            skipped.putArray("skipped").addObject().put("domain", "example.org").put("reason", "ROBOTS_DISALLOW");
            skipped.put("degraded", true);
            String tab = flightsTab(render(AgentJson.lenient().treeToValue(root, PlanResult.class), "10.60.0.50"));
            assertTrue(tab.contains("4 prices seen"), "observation count");
            assertTrue(tab.contains("median USD 300"), "median");
            assertTrue(tab.contains("stops not stated by the sources"), "stops basis");
            assertTrue(tab.contains("Nearby airports compared") && tab.contains("Chania (CHQ)") && tab.contains("USD 250"), tab);
            assertTrue(tab.contains("Aegean states a non-stop flight to HER"), "route info");
            assertTrue(tab.contains("Not read: example.org (Robots disallow)"), "skipped sites");
            assertFalse(tab.toLowerCase().contains("wikipedia"), "no Wikipedia text");
        }
    }

    /** The first option card: from its headline figure to the next option's headline figure. */
    private static String cardOf(String tab) {
        return cardOf(tab, "USD 560");
    }

    private static String cardOf(String tab, String headline) {
        int a = tab.indexOf(headline);
        int b = tab.indexOf("fs-4 fw-semibold", a + 5);
        assertTrue(a > 0);
        return tab.substring(a, b < 0 ? tab.length() : b);
    }
}
