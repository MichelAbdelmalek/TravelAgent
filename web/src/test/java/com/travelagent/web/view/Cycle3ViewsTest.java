package com.travelagent.web.view;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.travelagent.web.AbstractWebTest;
import com.travelagent.web.contract.PlanResult;
import com.travelagent.web.config.AppProperties;
import com.travelagent.web.export.MarkdownExporter;
import com.travelagent.web.security.LinkPolicy;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpSession;

/** Contract 1.7 in the templates: district badge, lean "free"/"not priced", intercity note, transit pass card. */
class Cycle3ViewsTest extends AbstractWebTest {

    private final MarkdownExporter exporter =
            new MarkdownExporter(new LinkPolicy(new AppProperties.Links(List.of(), List.of(), List.of())));

    private String page(PlanResult plan, String ip) throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of("t1", "Jane Traveler"));
        when(client.result(id)).thenReturn(Optional.of(plan));
        return mvc.perform(get("/plans/" + id).session(owner).with(remoteAddr(ip)))
                .andExpect(status().isOk()).andReturn().getResponse().getContentAsString();
    }

    private static String tab(String html, String id, String next) {
        int a = html.indexOf("id=\"tab-" + id + "\"");
        int b = html.indexOf("id=\"tab-" + next + "\"");
        assertTrue(a > 0 && b > a, id + " tab not found");
        return html.substring(a, b);
    }

    @Test
    void districtItemShowsANeutralBadgeNotMayNotExist() throws Exception {
        String t = tab(page(fixture("plan-result-v17.json"), "10.72.0.1"), "itinerary", "food");
        assertTrue(t.contains("District, explore on foot"), t);
        assertFalse(t.contains("place-notfound"));
    }

    @Test
    void leanTransferIsNotPricedAndNeverFree() throws Exception {
        String t = tab(page(fixture("plan-result-v17.json"), "10.72.0.2"), "budget", "checklist");
        assertTrue(t.contains("not priced"), t);
        int train = t.indexOf("Train to the next city");
        assertTrue(train > 0);
        String row = t.substring(train, t.indexOf("</li>", train));
        assertFalse(row.contains(">free<"), row);
        assertTrue(t.contains(">free<"), "a real free item still says free");
    }

    @Test
    void budgetShowsTheIntercityNote() throws Exception {
        String t = tab(page(fixture("plan-result-v17.json"), "10.72.0.3"), "budget", "checklist");
        assertTrue(t.contains("Within budget before travel between cities; see the warning."), t);
    }

    @Test
    void essentialsShowsTheTransitPassWithItsSource() throws Exception {
        String html = page(fixture("plan-result-v17.json"), "10.72.0.4");
        int a = html.indexOf("ta-transit-pass");
        assertTrue(a > 0, "transit pass card missing");
        String card = html.substring(a, a + 1800);
        assertTrue(card.contains("Deutschlandticket") && card.contains("66.80") && card.contains("calendar month"), card);
        assertTrue(card.contains("not valid on IC, EC or ICE"), card);
        assertTrue(card.contains("bahn.de") && card.contains("checked 2 Dec 2026"), card);
    }

    @Test
    void markdownFollows() throws Exception {
        String md = exporter.export(fixture("plan-result-v17.json"), Map.of());
        assertTrue(md.contains("District, explore on foot"), "district mark");
        assertTrue(md.contains("**Transit pass:** Deutschlandticket"), md);
        assertTrue(md.contains("Within budget before travel between cities"));
    }
}
