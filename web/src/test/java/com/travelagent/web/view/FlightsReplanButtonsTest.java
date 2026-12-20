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
import org.springframework.test.context.TestPropertySource;

/** "Use this flight" / "Re-plan with these dates" buttons and the "Your choice" badge (contract 1.21), flag on. */
@TestPropertySource(properties = "app.fares.replan-enabled=true")
class FlightsReplanButtonsTest extends AbstractWebTest {

    private static final String FIXTURE = "plan-result-flight-choices.json";

    private UUID id;

    private String render(PlanResult plan, String ip, String path) throws Exception {
        id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of("t1", "Jane Traveler"));
        when(client.result(id)).thenReturn(Optional.of(plan));
        return mvc.perform(get("/plans/" + id + path).session(owner).with(remoteAddr(ip)))
                .andExpect(status().isOk()).andReturn().getResponse().getContentAsString();
    }

    private static String flightsTab(String html) {
        int a = html.indexOf("id=\"tab-flights\"");
        int b = html.indexOf("id=\"tab-hotels\"");
        assertTrue(a > 0 && b > a, "flights tab not found");
        return html.substring(a, b);
    }

    private static String row(String tab, String pickId) {
        int a = tab.indexOf("data-choice-id=\"" + pickId + "\"");
        assertTrue(a > 0, "row " + pickId);
        int b = tab.indexOf("</tr>", a);
        return tab.substring(a, b);
    }

    private static int count(String s, String needle) {
        int n = 0;
        for (int i = s.indexOf(needle); i >= 0; i = s.indexOf(needle, i + needle.length())) {
            n++;
        }
        return n;
    }

    private static PlanResult withChosen(String chosen) throws Exception {
        JsonNode root = AgentJson.lenient().valueToTree(fixture(FIXTURE));
        ((ObjectNode) root.get("flights")).put("chosen_flight_id", chosen);
        return AgentJson.lenient().treeToValue(root, PlanResult.class);
    }

    @Test
    void replan_buttons_follow_dates_differ() throws Exception {
        String tab = flightsTab(render(fixture(FIXTURE), "10.62.0.1", ""));
        String exact = row(tab, "fp_4");
        assertTrue(exact.contains("flight-replan-form"), exact);
        assertTrue(exact.contains("Use this flight") && !exact.contains("Re-plan with these dates"));
        assertTrue(exact.contains("action=\"/plans/" + id + "/picks/fp_4/replan\""), exact);
        assertTrue(exact.contains("name=\"_csrf\""), exact);
        String nearby = row(tab, "fp_7");
        assertTrue(nearby.contains("Re-plan with these dates") && !nearby.contains("Use this flight"), nearby);
        assertTrue(nearby.contains("action=\"/plans/" + id + "/picks/fp_7/replan\"") && nearby.contains("name=\"_csrf\""));
    }

    @Test
    void print_view_has_no_replan_form() throws Exception {
        String tab = render(fixture(FIXTURE), "10.62.0.2", "/print");
        assertTrue(tab.contains("flight-choice-row"));
        assertFalse(tab.contains("flight-replan-form"));
        assertFalse(tab.contains("/replan"));
    }

    @Test
    void chosen_row_has_badge_and_no_form() throws Exception {
        String tab = flightsTab(render(withChosen("fp_4"), "10.62.0.3", ""));
        String chosen = row(tab, "fp_4");
        assertTrue(chosen.contains("flight-choice-chosen") && chosen.contains("Your choice"), chosen);
        assertFalse(chosen.contains("flight-replan-form"));
        assertEquals(1, count(tab, "flight-choice-chosen\""));
        assertTrue(row(tab, "fp_5").contains("flight-replan-form"));
    }
}
