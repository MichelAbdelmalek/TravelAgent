package com.travelagent.web.view;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.travelagent.web.AbstractWebTest;
import com.travelagent.web.client.AgentJson;
import com.travelagent.web.contract.PlanResult;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import java.time.Instant;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.mock.web.MockHttpSession;

/** Fare picks block (contract 1.17) on the Flights tab, through the real Thymeleaf pipeline. */
class FlightsFarePicksTemplateTest extends AbstractWebTest {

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

    private static String fareBlock(String tab) {
        return tab.substring(tab.indexOf("fare-picks"), tab.indexOf("flight-picks"));
    }

    private static int count(String haystack, String needle) {
        int n = 0;
        for (int i = haystack.indexOf(needle); i >= 0; i = haystack.indexOf(needle, i + needle.length())) {
            n++;
        }
        return n;
    }

    private interface Mutation {
        void apply(ObjectNode firstPick, ObjectNode secondPick);
    }

    private static PlanResult mutated(Mutation m) throws Exception {
        JsonNode root = AgentJson.lenient().valueToTree(fixture("plan-result-fare-picks.json"));
        JsonNode picks = root.get("flights").get("fare_picks");
        m.apply((ObjectNode) picks.get(0), (ObjectNode) picks.get(1));
        return AgentJson.lenient().treeToValue(root, PlanResult.class);
    }

    @Test
    void picks_block_renders_three_rows_above_options() throws Exception {
        String tab = flightsTab(render(fixture("plan-result-fare-picks.json"), "10.60.0.41"));
        assertTrue(tab.indexOf("fare-picks") < tab.indexOf("flight-picks"));
        assertEquals(3, count(tab, "class=\"card section-card fare-pick "));
        assertTrue(tab.contains("Best balance") && tab.contains("Non-stop") && tab.contains("Aviasales (cached price)"));
        assertTrue(tab.contains("Cached price, may have changed") && tab.contains("We may earn a commission"));
        assertFalse(tab.toLowerCase().contains("best price") || tab.toLowerCase().contains("cheapest on the market"));
    }

    @Test
    void not_stated_fields_say_so() throws Exception {
        String base = flightsTab(render(fixture("plan-result-fare-picks.json"), "10.60.0.42"));
        assertEquals(3, count(fareBlock(base), "not stated"), "bags are not stated on each of the three rows");
        String tab = flightsTab(render(mutated((a, b) -> ((ObjectNode) a.get("outbound")).putNull("arrive_at_local")),
                "10.60.0.43"));
        assertEquals(4, count(fareBlock(tab), "not stated"));
    }

    @Test
    void book_link_is_https_aviasales_with_rel_noopener() throws Exception {
        String tab = flightsTab(render(fixture("plan-result-fare-picks.json"), "10.60.0.44"));
        assertEquals(3, count(tab, "href=\"https://www.aviasales.com/"));
        assertTrue(tab.contains("rel=\"noopener noreferrer nofollow\"") && tab.contains("target=\"_blank\""));
        assertTrue(tab.contains(">Book<"));
    }

    @Test
    void no_picks_tab_has_no_fare_block() throws Exception {
        String tab = flightsTab(render(fixture("plan-result-flights.json"), "10.60.0.45"));
        assertFalse(tab.contains("fare-picks"));
        assertFalse(tab.contains("We may earn a commission"));
    }

    @Test
    void provider_values_are_escaped() throws Exception {
        PlanResult p = mutated((a, b) -> ((ObjectNode) a.get("outbound")).putArray("carrier_names").add("<script>x</script>"));
        String tab = flightsTab(render(p, "10.60.0.46"));
        assertTrue(tab.contains("&lt;script&gt;"));
        assertFalse(tab.contains("<script>x"));
    }

    @Test
    void book_link_off_allowlist_not_rendered() throws Exception {
        PlanResult p = mutated((a, b) -> ((ObjectNode) a.get("book_link")).put("url", "https://evil.example/x"));
        String tab = flightsTab(render(p, "10.60.0.47"));
        assertEquals(2, count(tab, "href=\"https://www.aviasales.com/"));
        assertFalse(tab.contains("evil.example"));
    }

    @Test
    void live_source_says_checked_live() throws Exception {
        PlanResult p = mutated((a, b) -> a.put("source", "DUFFEL_LIVE"));
        String tab = flightsTab(render(p, "10.60.0.48"));
        assertTrue(tab.contains("Duffel (checked live)") && tab.contains("Checked live"));
    }

    @Test
    void book_via_agent_row_has_no_aviasales_href() throws Exception {
        PlanResult p = mutated((a, b) -> a.put("book_via_agent", true));
        String tab = flightsTab(render(p, "10.60.0.49"));
        assertEquals(2, count(tab, "href=\"https://www.aviasales.com/"));
        List<FlightView.FareRow> rows = FlightView.fareRows(p.flights(), links, fmt, Instant.now());
        assertEquals(3, rows.size());
        assertTrue(rows.get(0).bookViaAgent());
        assertEquals(null, rows.get(0).book());
    }

    @Test
    void freshness_hours_and_future_seen_at() throws Exception {
        PlanResult p = mutated((a, b) -> b.put("seen_at", "2027-04-01T09:00:00Z"));
        List<FlightView.FareRow> rows = FlightView.fareRows(p.flights(), links, fmt,
                Instant.parse("2027-04-01T12:30:00Z"));
        assertEquals("fares.fresh.hours", rows.get(1).freshnessKey());
        assertEquals(3L, rows.get(1).freshnessHours());
        List<FlightView.FareRow> future = FlightView.fareRows(p.flights(), links, fmt,
                Instant.parse("2027-03-01T00:00:00Z"));
        assertEquals("fares.fresh.unknown", future.get(1).freshnessKey());
        assertEquals(null, future.get(1).freshnessHours());
    }

    @Test
    void unknown_source_keeps_row_without_source_key() throws Exception {
        PlanResult p = mutated((a, b) -> a.put("source", "SOMETHING_NEW"));
        List<FlightView.FareRow> rows = FlightView.fareRows(p.flights(), links, fmt, Instant.now());
        assertEquals(3, rows.size());
        assertEquals(null, rows.get(0).sourceKey());
        assertEquals("fares.source.AVIASALES_CACHED", rows.get(1).sourceKey());
    }

    @Test
    void unknown_label_is_dropped_from_the_row() throws Exception {
        PlanResult p = mutated((a, b) -> a.putArray("labels").add("BEST_BALANCE").add("MYSTERY"));
        List<FlightView.FareRow> rows = FlightView.fareRows(p.flights(), links, fmt, Instant.now());
        assertEquals(List.of("fares.label.BEST_BALANCE"), rows.get(0).labelKeys());
        assertFalse(flightsTab(render(p, "10.60.0.50")).contains("MYSTERY"));
    }

    private static PlanResult duffelMutated(Mutation m) throws Exception {
        JsonNode root = AgentJson.lenient().valueToTree(fixture("plan-result-fare-picks-duffel.json"));
        JsonNode picks = root.get("flights").get("fare_picks");
        m.apply((ObjectNode) picks.get(0), (ObjectNode) picks.get(1));
        return AgentJson.lenient().treeToValue(root, PlanResult.class);
    }

    @Test
    void duffel_row_has_post_form_with_csrf_and_no_href() throws Exception {
        String block = fareBlock(flightsTab(render(fixture("plan-result-fare-picks-duffel.json"), "10.60.0.51")));
        assertEquals(3, count(block, "<form "));
        assertTrue(block.contains("method=\"post\"") && block.contains("/fares/fp_1/book\""), block);
        assertTrue(block.contains("name=\"_csrf\""), block);
        assertTrue(block.contains("You choose and pay for the flight on Duffel"), block);
        assertFalse(block.contains("href="), block);
        assertFalse(block.toLowerCase().contains("duffel.com"), block);
    }

    @Test
    void duffel_row_says_checked_live() throws Exception {
        String block = fareBlock(flightsTab(render(fixture("plan-result-fare-picks-duffel.json"), "10.60.0.52")));
        assertTrue(block.contains("Duffel (checked live)") && block.contains("Checked live"), block);
        assertTrue(block.contains("1 checked bag(s) per person") && block.contains("No checked bag"), block);
        assertEquals(1, count(block, "not stated"), "only the third row has no bag statement");
    }

    @Test
    void duffel_row_without_links_flag_has_no_button() throws Exception {
        PlanResult p = duffelMutated((a, b) -> a.put("book_via_agent", false));
        String block = fareBlock(flightsTab(render(p, "10.60.0.53")));
        assertEquals(2, count(block, "<form "));
        assertFalse(block.contains("/fares/fp_1/book"), block);
    }

    @Test
    void print_and_markdown_have_no_duffel_button() throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of("t1", "Jane Traveler"));
        when(client.result(id)).thenReturn(Optional.of(fixture("plan-result-fare-picks-duffel.json")));
        String html = mvc.perform(get("/plans/" + id + "/print").session(owner).with(remoteAddr("10.60.0.54")))
                .andExpect(status().isOk()).andReturn().getResponse().getContentAsString();
        String block = fareBlock(html);
        assertFalse(block.contains("<form ") || block.contains("/book") || block.contains("_csrf"), block);
        assertTrue(block.contains("Duffel (checked live)"), block);
    }

    @Test
    void fare_notice_expired_rendered() throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of("t1", "Jane Traveler"));
        when(client.result(id)).thenReturn(Optional.of(fixture("plan-result-fare-picks-duffel.json")));
        when(client.fareBookLink(org.mockito.ArgumentMatchers.eq(id), org.mockito.ArgumentMatchers.eq("fp_1")))
                .thenThrow(new com.travelagent.web.client.AgentServiceException.Conflict());
        String html = mvc.perform(org.springframework.test.web.servlet.request.MockMvcRequestBuilders
                        .post("/plans/" + id + "/fares/fp_1/book").session(owner).with(remoteAddr("10.60.0.55"))
                        .with(org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf()))
                .andExpect(status().isOk()).andReturn().getResponse().getContentAsString();
        String tab = flightsTab(html);
        int notice = tab.indexOf("The price changed or the offer is gone");
        assertTrue(notice > 0, "notice missing");
        assertTrue(notice < tab.indexOf("fare-picks"), "notice must be above the fare block");
    }
}
