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
        assertTrue(tab.contains("seen up to USD 1,610"));
        assertTrue(tab.contains("Overnight layover: unknown"), "null facts say unknown");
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
                o.labels(), o.priceBasis(), o.priceLow(), o.priceHigh(), o.priceObservations(), o.priceScore(),
                o.durationScore(), o.comfortScore(), o.valueScore(), o.comfortConfidence(), o.reasons(), o.missing(),
                List.of("max_stops"));
        var section = new PlanResult.FlightSection(f.dataSource(), f.searchParams(), List.of(bad), f.searchLinks(),
                f.tips(), new PlanResult.FlightPicks("f1", "f1", "f1"), f.picksSummary(), f.airlineLinks(),
                f.research(), f.scoring(), f.routeFacts());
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
}
