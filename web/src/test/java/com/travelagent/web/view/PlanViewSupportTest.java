package com.travelagent.web.view;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.travelagent.web.client.AgentJson;
import com.travelagent.web.contract.Money;
import com.travelagent.web.contract.PlanResult;
import java.math.BigDecimal;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import org.junit.jupiter.api.Test;

/** A7.8-6: notices grouped by tab and de-duplicated by code; Fmt helpers of R3. */
class PlanViewSupportTest {

    private static PlanResult withWarnings(String... codes) throws Exception {
        ObjectNode root = (ObjectNode) AgentJson.lenient()
                .readTree(Files.readAllBytes(Path.of("..", "contracts", "examples", "plan_result_1_5.json")));
        ArrayNode arr = ((ObjectNode) root.get("overview")).putArray("warnings");
        for (String c : codes) {
            arr.addObject().put("severity", "INFO").put("code", c).put("message", "Message of " + c);
        }
        return AgentJson.lenient().treeToValue(root, PlanResult.class);
    }

    @Test
    void groupsByTabAndKeepsEachCodeOnce() throws Exception {
        PlanResult p = withWarnings("VISA_KB_STALE", "BUDGET_OVER", "VISA_KB_STALE", "PLACE_VERIFY_UNAVAILABLE_DINING",
                "ITINERARY_AI_WRITTEN", "HOTELS_RULE_BASED", "SOMETHING_ELSE", "BUDGET_OVER");
        List<PlanViewSupport.WarningGroup> groups = PlanViewSupport.warningGroups(p);
        assertEquals(List.of("General", "Visa and documents", "Stays", "Itinerary", "Food", "Budget"),
                groups.stream().map(PlanViewSupport.WarningGroup::title).toList());
        long total = groups.stream().mapToLong(g -> g.warnings().size()).sum();
        assertEquals(6, total, "each code appears once");
        assertEquals("PLACE_VERIFY_UNAVAILABLE_DINING", groups.get(4).warnings().get(0).code());
    }

    @Test
    void noWarningsMeansNoGroups() throws Exception {
        assertTrue(PlanViewSupport.warningGroups(withWarnings()).isEmpty());
        assertTrue(PlanViewSupport.warningGroups(null).isEmpty());
    }

    @Test
    void monthHintGoesToFlightsBesideScanNotice() throws Exception {
        List<PlanViewSupport.WarningGroup> groups =
                PlanViewSupport.warningGroups(withWarnings("FLIGHT_SCAN_NO_PRICE", "FLIGHT_MONTH_HINT", "FLIGHT_MONTH_HINT"));
        assertEquals(1, groups.size());
        assertEquals("Flights", groups.get(0).title());
        assertEquals(List.of("FLIGHT_SCAN_NO_PRICE", "FLIGHT_MONTH_HINT"),
                groups.get(0).warnings().stream().map(PlanResult.Warning::code).toList());
    }

    @Test
    void moneyAbsAndUncappedPercent() {
        Fmt fmt = new Fmt();
        assertEquals("USD 1,754.14", fmt.moneyAbs(new Money(new BigDecimal("-1754.14"), "USD")));
        assertEquals("USD 10", fmt.moneyAbs(new Money(new BigDecimal("10"), "USD")));
        assertEquals("—", fmt.moneyAbs(null));
        Money part = new Money(new BigDecimal("2254.14"), "USD");
        Money whole = new Money(new BigDecimal("500"), "USD");
        assertEquals(451, fmt.percentUncapped(part, whole));
        assertEquals(100, fmt.percent(part, whole), "the bar width stays capped");
        assertEquals(0, fmt.percentUncapped(part, new Money(BigDecimal.ZERO, "USD")));
    }
}
