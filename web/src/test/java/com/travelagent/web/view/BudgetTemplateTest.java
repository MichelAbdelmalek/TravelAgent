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
import java.io.InputStream;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpSession;

/** Budget tab with contract 1.2: INCOMPLETE status, not-estimated categories and rough estimate badges. */
class BudgetTemplateTest extends AbstractWebTest {

    private String render(PlanResult plan, String ip) throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of("t1", "Jane Traveler"));
        when(client.result(id)).thenReturn(Optional.of(plan));
        String html = mvc.perform(get("/plans/" + id).session(owner).with(remoteAddr(ip)))
                .andExpect(status().isOk()).andReturn().getResponse().getContentAsString();
        int a = html.indexOf("id=\"tab-budget\"");
        int b = html.indexOf("id=\"tab-checklist\"");
        assertTrue(a > 0 && b > a, "budget tab not found");
        return html.substring(a, b);
    }

    private static PlanResult withBudget(String status, boolean notEstimated) throws Exception {
        try (InputStream in = BudgetTemplateTest.class.getResourceAsStream("/fixtures/plan-result-v12.json")) {
            JsonNode root = AgentJson.lenient().readTree(in);
            ObjectNode b = (ObjectNode) root.get("budget");
            b.put("status", status);
            if (!notEstimated) {
                b.putArray("not_estimated");
            }
            return AgentJson.lenient().treeToValue(root, PlanResult.class);
        }
    }

    private static int count(String haystack, String needle) {
        int n = 0;
        for (int i = haystack.indexOf(needle); i >= 0; i = haystack.indexOf(needle, i + needle.length())) {
            n++;
        }
        return n;
    }

    @Test
    void incompleteBudgetIsShownAsIncompleteNeverAsUnder() throws Exception {
        String tab = render(fixture("plan-result-v12.json"), "10.71.0.1");
        assertTrue(tab.contains("budget-incomplete"));
        assertTrue(tab.contains("Incomplete budget."));
        assertTrue(tab.contains("The difference below is not a saving."));
        assertTrue(tab.contains("Difference so far (not a saving)"));
        assertFalse(tab.contains("Left over"));
        assertFalse(tab.contains(">Under<"));
        assertFalse(tab.matches("(?s).*class=\"progress-bar [^\"]*bg-success.*"), "progress bar must not be green");
        assertTrue(tab.contains("progress-bar bg-secondary"));
        assertTrue(tab.matches("(?s).*status-badge text-bg-warning[^>]*>Incomplete<.*"), tab);
        assertTrue(tab.contains("Share of budget used (partial, costs missing)"));
    }

    @Test
    void notEstimatedCategoriesAreListedWithTheReason() throws Exception {
        String tab = render(fixture("plan-result-v12.json"), "10.71.0.2");
        assertTrue(tab.contains("Not estimated:"));
        assertTrue(tab.contains("<strong>Local transport</strong>"));
        assertTrue(tab.contains("no estimate was possible from the data available"));
    }

    @Test
    void costTableAndDistanceLinesAreBadgedRoughEstimate() throws Exception {
        // the example has exactly one COST_TABLE line (food)
        String tab = render(fixture("plan-result-v12.json"), "10.71.0.3");
        assertEquals(1, count(tab, "rough-badge"));
        assertTrue(tab.contains("Rough estimate"));

        // a DISTANCE line is flagged the same way
        PlanResult p = fixture("plan-result-v12.json");
        var lines = new java.util.ArrayList<>(p.budget().lines());
        var first = lines.get(0);
        lines.set(0, new PlanResult.BudgetLine(first.category(), first.description(), first.amount(),
                "ESTIMATED", first.inScope(), "DISTANCE"));
        var b = p.budget();
        PlanResult p2 = new PlanResult(p.contractVersion(), p.jobId(), p.generatedAt(), p.status(),
                p.sectionStatus(), p.dataSources(), p.disclaimer(), p.usage(), p.overview(), p.visa(), p.flights(),
                p.hotels(), p.itinerary(), p.dining(), new PlanResult.BudgetSection(b.currency(), b.userBudget(),
                        b.travelersCount(), lines, b.totalEstimated(), b.totalInScope(), b.budgetTotal(),
                        b.difference(), b.status(), b.fxRatesUsed(), b.savingsTips(), b.notEstimated()),
                p.essentials(), p.checklist(), p.sources());
        assertEquals(2, count(render(p2, "10.71.0.4"), "rough-badge"));
    }

    @Test
    void completeUnderBudgetStillShowsUnderAndNoIncompleteNotice() throws Exception {
        String tab = render(withBudget("UNDER", false), "10.71.0.5");
        assertFalse(tab.contains("budget-incomplete"));
        assertTrue(tab.contains("Left over"));
        assertTrue(tab.matches("(?s).*status-badge text-bg-success[^>]*>Under<.*"));
    }

    @Test
    void overBudgetWithMissingCategoriesStaysOverAndStillListsThem() throws Exception {
        String tab = render(withBudget("OVER", true), "10.71.0.6");
        assertTrue(tab.contains("Over budget by"));
        assertTrue(tab.contains("Some costs are missing."));
        assertTrue(tab.contains("<strong>Local transport</strong>"));
    }

    @Test
    void oldContractJsonWithoutNewFieldsStillRenders() throws Exception {
        String tab = render(fixture("plan-result.json"), "10.71.0.7");
        assertFalse(tab.contains("budget-incomplete"));
        assertFalse(tab.contains("rough-badge"));
        assertTrue(tab.contains("Share of budget used"));
    }
}
