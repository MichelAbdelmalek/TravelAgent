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
                "ESTIMATED", first.inScope(), "DISTANCE", null, null, null));
        var b = p.budget();
        PlanResult p2 = new PlanResult(p.contractVersion(), p.jobId(), p.generatedAt(), p.status(),
                p.sectionStatus(), p.dataSources(), p.disclaimer(), p.usage(), p.overview(), p.visa(), p.flights(),
                p.hotels(), p.itinerary(), p.dining(), new PlanResult.BudgetSection(b.currency(), b.userBudget(),
                        b.travelersCount(), lines, b.totalEstimated(), b.totalInScope(), b.budgetTotal(),
                        b.difference(), b.status(), b.fxRatesUsed(), b.savingsTips(), b.notEstimated(),
                        null, null, null, null, null, null, null, null),
                p.essentials(), p.checklist(), p.sources(), p.basedOnJobId(), p.placesToVisit());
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

    @Test
    void overBudgetShowsTheSavingsTipsUnderWaysToCloseTheGap() throws Exception {
        String tab = render(fixture("plan-result-v14.json"), "10.82.0.1");
        assertTrue(tab.contains("Ways to close the gap"), tab);
        assertTrue(tab.contains("Shorten the trip by 1 night to save about USD 180."));
        assertTrue(tab.contains("rough planning figures"));
        assertFalse(tab.contains("Ways to save<"));
    }

    @Test
    void notOverBudgetKeepsWaysToSaveAndNoTipsMeansNoCard() throws Exception {
        PlanResult p = withBudget("UNDER", false);
        String tab = render(p, "10.82.0.2");
        assertFalse(tab.contains("Ways to close the gap"));
        JsonNode root = AgentJson.lenient().valueToTree(fixture("plan-result-v14.json"));
        ((ObjectNode) root.get("budget")).putArray("savings_tips");
        String none = render(AgentJson.lenient().treeToValue(root, PlanResult.class), "10.82.0.3");
        assertFalse(none.contains("Ways to close the gap") || none.contains("rough planning figures"));
    }

    // ---- A7 (contract 1.5): R3 strings, the two columns, the realistic minimum

    private static ObjectNode example15() throws Exception {
        return (ObjectNode) AgentJson.lenient().readTree(java.nio.file.Files.readAllBytes(
                java.nio.file.Path.of("..", "contracts", "examples", "plan_result_1_5.json")));
    }

    private static PlanResult asPlan(ObjectNode root) throws Exception {
        return AgentJson.lenient().treeToValue(root, PlanResult.class);
    }

    private static void money(ObjectNode parent, String field, double amount) {
        ((ObjectNode) parent.get(field)).put("amount", amount);
    }

    @Test
    void overBudgetShowsTheAbsoluteAmountAndAnUncappedPercentage() throws Exception {
        ObjectNode root = example15();
        ObjectNode b = (ObjectNode) root.get("budget");
        b.putNull("lean_plan");
        b.putNull("minimum_estimate");
        b.remove("share_of_budget_pct");  // the fallback computes the share from the totals
        money(b, "budget_total", 500);
        money(b, "total_in_scope", 2254.14);
        money(b, "difference", -1754.14);
        String tab = render(asPlan(root), "10.91.0.1");
        assertTrue(tab.contains("Over budget by"), tab);
        assertTrue(tab.contains("USD 1,754.14"));
        assertFalse(tab.contains("-1,754.14") || tab.contains("USD -1"), "no minus sign after 'Over budget by'");
        assertTrue(tab.contains("451%"), tab);
        assertTrue(tab.contains("data-pct=\"100\""), "the bar stays capped at 100");

        b.put("share_of_budget_pct", 451);  // a server-computed share wins
        assertTrue(render(asPlan(root), "10.91.0.2").contains("451%"));
    }

    @Test
    void lowestPlausibleHeadingWhenTheNoteSaysSo() throws Exception {
        ObjectNode root = example15();
        ((ObjectNode) root.get("budget")).put("minimum_note",
                "Lowest plausible for these dates: the flight is the lowest round-trip teaser seen, not a dated fare (rough planning figures).");
        String tab = render(asPlan(root), "10.91.0.9");
        assertEquals(1, count(tab, ">Lowest plausible for these dates:</span>"), tab);
        assertEquals(0, count(tab, "Realistic minimum for these dates:"));
    }

    @Test
    void leanPlanShowsAsPlannedAndLeanColumnsAndOneRealisticMinimum() throws Exception {
        String tab = render(asPlan(example15()), "10.91.0.3");
        assertTrue(tab.contains("As planned") && tab.contains("Lean version"));
        assertEquals(2, count(tab, "col-lg-6"));
        assertTrue(tab.contains("Your budget of USD 3,000 covers 54% of this plan as written"));
        assertTrue(tab.contains("dorm bed, 6 nights"), tab);
        assertTrue(tab.contains("Cheapest option found (f2)"));
        assertTrue(tab.contains("Dorm bed instead of a hotel room (saves about USD 1,100)."));
        assertTrue(tab.contains("Even the lean version costs about USD 3,318"));
        assertTrue(tab.contains("A suggestion only: your dates are unchanged."));
        assertTrue(tab.contains("<details") && tab.contains("Lean day list"));
        assertEquals(1, count(tab, "Realistic minimum for these dates:"));
        assertFalse(tab.contains("paid item(s) dropped"), "the left-out count is not a paid-only count (A11.3b)");
        assertTrue(tab.contains("dorm bed, per bed per night"), "unit notes are shown on the lines");
        assertFalse(tab.contains("style=") || tab.contains("<script"), "no inline style or script (CSP)");
    }

    @Test
    void aiIntroOfTheLeanPlanIsLabelled() throws Exception {
        ObjectNode root = example15();
        ObjectNode lean = (ObjectNode) root.get("budget").get("lean_plan");
        lean.put("intro_text", "The lean version is a rough planning level.");
        lean.put("intro_ai_generated", true);
        String tab = render(asPlan(root), "10.91.0.4");
        assertTrue(tab.contains("The lean version is a rough planning level.") && tab.contains("AI-written, verify"));
    }

    @Test
    void noLeanBlockWhenThereIsNoLeanPlan() throws Exception {
        ObjectNode root = example15();
        ObjectNode b = (ObjectNode) root.get("budget");
        b.putNull("lean_plan");
        b.putNull("minimum_estimate");
        String tab = render(asPlan(root), "10.91.0.5");
        assertFalse(tab.contains("Lean version") || tab.contains("Realistic minimum") || tab.contains("As planned"));
    }

    @Test
    void betweenCitiesLineAndCostUnknownBadgeRender() throws Exception {
        try (InputStream in = BudgetTemplateTest.class.getResourceAsStream("/fixtures/plan-result-v12.json")) {
            com.fasterxml.jackson.databind.JsonNode root = com.travelagent.web.client.AgentJson.lenient().readTree(in);
            ((com.fasterxml.jackson.databind.node.ObjectNode) root.get("budget").get("lines").get(0)).put("line_kind", "INTERCITY");
            String tab = render(com.travelagent.web.client.AgentJson.lenient().treeToValue(root, PlanResult.class), "10.71.0.31");
            assertTrue(tab.contains("Between cities"));
        }
    }
}
