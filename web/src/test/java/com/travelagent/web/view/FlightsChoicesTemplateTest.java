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
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpSession;

/** Flight choices table and notice (contract 1.19) on the Flights tab, through the real Thymeleaf pipeline. */
class FlightsChoicesTemplateTest extends AbstractWebTest {

    private static final String FIXTURE = "plan-result-flight-choices.json";

    private String render(PlanResult plan, String ip, String path) throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of("t1", "Jane Traveler"));
        when(client.result(id)).thenReturn(Optional.of(plan));
        return mvc.perform(get("/plans/" + id + path).session(owner).with(remoteAddr(ip)))
                .andExpect(status().isOk()).andReturn().getResponse().getContentAsString();
    }

    private String render(PlanResult plan, String ip) throws Exception {
        return render(plan, ip, "");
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

    private interface Mutation {
        void apply(ObjectNode flights);
    }

    private static PlanResult mutated(Mutation m) throws Exception {
        JsonNode root = AgentJson.lenient().valueToTree(fixture(FIXTURE));
        m.apply((ObjectNode) root.get("flights"));
        return AgentJson.lenient().treeToValue(root, PlanResult.class);
    }

    @Test
    void three_choices_render_three_rows_and_the_notice_above_everything() throws Exception {
        String tab = flightsTab(render(fixture(FIXTURE), "10.61.0.1"));
        assertEquals(4, count(tab, "class=\"flight-choice-row\""), tab);
        assertTrue(tab.contains("Berlin") && tab.contains("Munich") && tab.contains("Frankfurt"));
        assertTrue(tab.contains("flight-choices"));
        assertTrue(tab.contains("We could not tell which airport you leave from"));
        assertTrue(tab.indexOf("flight-notice-box") < tab.indexOf("flight-disclaimer"), "notice is at the very top");
        assertTrue(tab.indexOf("flight-notice-box") < tab.indexOf("fare-picks"));
        assertTrue(tab.indexOf("fare-picks") < tab.indexOf("flight-choices"));
        assertTrue(tab.contains("table-responsive"));
        assertTrue(tab.contains("Cheapest") && tab.contains("Fewest stops") && tab.contains("Best price per hour"));
        assertTrue(tab.contains("Aviasales (cached price)") && tab.contains("USD 410"));
    }

    @Test
    void a_choice_without_a_book_link_has_no_button() throws Exception {
        String tab = flightsTab(render(fixture(FIXTURE), "10.61.0.2"));
        String table = tab.substring(tab.indexOf("flight-choices"));
        table = table.substring(0, table.indexOf("</table>"));
        assertEquals(2, count(table, "href=\"https://www.aviasales.com/"), "the Munich choice has no link");
        assertEquals(2, count(table, "rel=\"noopener noreferrer nofollow\""), "two buttons, none for Munich");
    }

    @Test
    void book_link_off_allowlist_is_not_rendered() throws Exception {
        PlanResult p = mutated(f -> ((ObjectNode) f.get("flight_choices").get(0).get("pick").get("book_link"))
                .put("url", "https://evil.example/x"));
        String tab = flightsTab(render(p, "10.61.0.3"));
        assertFalse(tab.contains("evil.example"));
    }

    @Test
    void agent_booked_choice_posts_to_the_choice_id() throws Exception {
        PlanResult p = mutated(f -> ((ObjectNode) f.get("flight_choices").get(0).get("pick")).put("book_via_agent", true));
        String table = flightsTab(render(p, "10.61.0.4"));
        assertTrue(table.contains("/fares/fp_4/book\""), table);
        assertTrue(table.contains("name=\"_csrf\""));
    }

    @Test
    void notice_with_markup_is_escaped() throws Exception {
        PlanResult p = mutated(f -> ((ObjectNode) f.get("flight_notice")).put("text", "<script>alert(1)</script> note"));
        String tab = flightsTab(render(p, "10.61.0.5"));
        assertTrue(tab.contains("&lt;script&gt;alert(1)&lt;/script&gt; note"));
        assertFalse(tab.contains("<script>alert(1)"));
    }

    @Test
    void choice_fields_with_markup_are_escaped() throws Exception {
        PlanResult p = mutated(f -> {
            ObjectNode c = (ObjectNode) f.get("flight_choices").get(0);
            c.put("airport_city", "<b>x</b>");
            c.putArray("rank_reasons").add("<i>y</i>");
        });
        String tab = flightsTab(render(p, "10.61.0.6"));
        assertFalse(tab.contains("<b>x</b>") || tab.contains("<i>y</i>"));
        assertTrue(tab.contains("&lt;b&gt;x&lt;/b&gt;"));
    }

    @Test
    void unknown_codes_and_reasons_do_not_crash() throws Exception {
        PlanResult p = mutated(f -> {
            ((ObjectNode) f.get("flight_notice")).put("code", "SOMETHING_NEW");
            ((ObjectNode) f.get("flight_choices").get(0)).putArray("rank_reasons").add("MYSTERY");
        });
        String tab = flightsTab(render(p, "10.61.0.7"));
        assertEquals(4, count(tab, "class=\"flight-choice-row\""));
        assertFalse(tab.contains("MYSTERY"));
    }

    @Test
    void empty_choices_and_no_notice_render_nothing_new() throws Exception {
        PlanResult p = mutated(f -> {
            f.putArray("flight_choices");
            f.putNull("flight_notice");
        });
        String tab = flightsTab(render(p, "10.61.0.8"));
        assertFalse(tab.contains("flight-choices") || tab.contains("flight-notice-box"));
    }

    @Test
    void result_without_the_new_fields_renders_as_before() throws Exception {
        String tab = flightsTab(render(fixture("plan-result-fare-picks.json"), "10.61.0.9"));
        assertFalse(tab.contains("flight-choices") || tab.contains("flight-notice-box"));
        assertEquals(3, count(tab, "class=\"card section-card fare-pick "));
    }

    @Test
    void print_view_has_the_rows_without_book_buttons() throws Exception {
        String html = render(fixture(FIXTURE), "10.61.0.10", "/print");
        assertEquals(4, count(html, "class=\"flight-choice-row\""));
        assertTrue(html.contains("We could not tell which airport you leave from"));
        String table = html.substring(html.indexOf("flight-choices"));
        assertFalse(table.substring(0, table.indexOf("</table>")).contains("href=\"https://www.aviasales.com/"));
    }

    private static String hamRow(String html) {
        int a = html.indexOf("data-choice-id=\"fp_7\"");
        assertTrue(a > 0, "nearby row not found");
        return html.substring(a, html.indexOf("</tr>", a));
    }

    @Test
    void nearby_choice_shows_the_badge_and_its_real_dates() throws Exception {
        String tab = flightsTab(render(fixture(FIXTURE), "10.61.0.11"));
        assertEquals(1, count(tab, "flight-choice-dates-differ"), "only the nearby row has the badge");
        String row = hamRow(tab);
        assertTrue(row.contains("flight-choice-dates-differ"), row);
        assertTrue(row.contains(">Different dates<"), row);
        assertTrue(row.contains("10 Mar") && row.contains("18 Mar"), row);
    }

    @Test
    void print_view_shows_the_badge_without_book() throws Exception {
        String html = render(fixture(FIXTURE), "10.61.0.12", "/print");
        String row = hamRow(html);
        assertTrue(row.contains("flight-choice-dates-differ") && row.contains("Different dates"), row);
        assertFalse(row.contains("href=") || row.contains("<form") || row.contains("/book"), row);
    }

    @Test
    void missing_dates_differ_renders_no_badge() throws Exception {
        PlanResult p = mutated(f -> ((ObjectNode) f.get("flight_choices").get(3)).remove("dates_differ"));
        String tab = flightsTab(render(p, "10.61.0.13"));
        assertFalse(tab.contains("flight-choice-dates-differ") || tab.contains("Different dates"));
    }

    @Test
    void book_link_off_allowlist_is_not_rendered_on_a_nearby_choice() throws Exception {
        PlanResult p = mutated(f -> {
            ObjectNode c = (ObjectNode) f.get("flight_choices").get(0);
            c.put("dates_differ", true);
            ((ObjectNode) c.get("pick").get("book_link")).put("url", "https://evil.example/x");
        });
        String tab = flightsTab(render(p, "10.61.0.14"));
        assertFalse(tab.contains("evil.example"));
        assertEquals(2, count(tab, "flight-choice-dates-differ"));
    }

    @Test
    void replan_disabled_shows_no_button() throws Exception {
        String tab = flightsTab(render(fixture(FIXTURE), "10.61.0.40"));
        assertFalse(tab.contains("flight-replan-form"));
        assertFalse(tab.contains("/replan"));
    }
}
