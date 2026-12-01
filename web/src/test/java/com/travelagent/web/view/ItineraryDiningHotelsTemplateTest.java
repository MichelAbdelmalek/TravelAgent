package com.travelagent.web.view;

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
import java.util.regex.Pattern;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpSession;

/** Hotels, Itinerary and Food tabs with contract 1.2 labelling, rendered through the real Thymeleaf pipeline. */
class ItineraryDiningHotelsTemplateTest extends AbstractWebTest {

    private static final String HEADER = "AI-written, verify";
    private static final String ITEM = "ai-item-badge\"";
    private static final String ITEM_TEXT = "AI-suggested, may not exist, verify";

    private String render(PlanResult plan, String ip) throws Exception {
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

    private static String hotels(String html) {
        return tab(html, "hotels", "itinerary");
    }

    private static String itinerary(String html) {
        return tab(html, "itinerary", "food");
    }

    private static String food(String html) {
        return tab(html, "food", "budget");
    }

    private static int count(String haystack, String needle) {
        int n = 0;
        for (int i = haystack.indexOf(needle); i >= 0; i = haystack.indexOf(needle, i + needle.length())) {
            n++;
        }
        return n;
    }

    /** The shared example with content_origin removed (RULES) and every AI marker stripped. */
    private static PlanResult asRules() throws Exception {
        try (InputStream in = ItineraryDiningHotelsTemplateTest.class
                .getResourceAsStream("/fixtures/plan-result-v12.json")) {
            JsonNode root = AgentJson.lenient().readTree(in);
            for (String s : new String[] {"hotels", "itinerary", "dining"}) {
                ((ObjectNode) root.get(s)).put("content_origin", "RULES");
            }
            strip(root);
            return AgentJson.lenient().treeToValue(root, PlanResult.class);
        }
    }

    private static void strip(JsonNode n) {
        if (n.isObject()) {
            ObjectNode o = (ObjectNode) n;
            if (o.has("ai_generated")) {
                o.put("ai_generated", false);
                o.putArray("verify_links");
            }
            if (o.has("source") && "AI_SUGGESTION".equals(o.get("source").asText())) {
                o.put("source", "WEB_SEARCH");
            }
        }
        n.forEach(ItineraryDiningHotelsTemplateTest::strip);
    }

    @Test
    void aiDraftTabsShowHeaderBadgeAndFixedNotice() throws Exception {
        String html = render(fixture("plan-result-v12.json"), "10.70.0.1");
        for (String t : new String[] {hotels(html), itinerary(html), food(html)}) {
            assertTrue(t.contains(HEADER), t);
            assertTrue(t.contains("data-origin=\"AI_DRAFT\""));
            assertFalse(t.contains("Rule-based"));
        }
        assertTrue(hotels(html).contains("not hotel recommendations"));
        assertTrue(itinerary(html).contains("It is not verified"));
        assertTrue(food(html).contains("not verified restaurants"));
    }

    @Test
    void onlyAiGeneratedItemsGetTheItemBadgeAndVerifyLinks() throws Exception {
        String html = render(fixture("plan-result-v12.json"), "10.70.0.2");
        // one AI hotel, one AI itinerary item, one AI restaurant (plus "Where to eat" repeats none: ids empty or not)
        assertTrue(count(hotels(html), ITEM) == 1, hotels(html));
        assertTrue(count(itinerary(html), ITEM) >= 1);
        assertTrue(count(food(html), ITEM) == 1);
        assertTrue(food(html).contains("<span class=\"badge text-bg-warning ai-item-badge\">" + ITEM_TEXT + "</span>"));
        assertTrue(hotels(html).contains("Check on Google Maps"));
        assertTrue(hotels(html).contains("Search the web"));
        assertTrue(food(html).contains("Search the web"));
        assertTrue(hotels(html).contains("href=\"https://www.google.com/search?q=Hotel%20Example%20Bastille%20Paris\""));
    }

    @Test
    void ruleBasedContentHasNoAiBadgesAndAGentleRuleBasedTag() throws Exception {
        String html = render(asRules(), "10.70.0.3");
        for (String t : new String[] {hotels(html), itinerary(html), food(html)}) {
            assertFalse(t.contains(HEADER), t);
            assertFalse(t.contains(ITEM), t);
            assertFalse(t.contains("Check on Google Maps"));
            assertTrue(t.contains("Rule-based"));
        }
    }

    @Test
    void oldContractJsonWithoutAnyNewFieldStillRenders() throws Exception {
        // the 1.0 fixture and the 1.1 flights fixture have no content_origin, ai_generated or verify_links
        for (String f : new String[] {"plan-result.json", "plan-result-flights.json"}) {
            String html = render(fixture(f), "10.70.0.4" + f.length());
            assertFalse(hotels(html).contains(HEADER));
            assertFalse(itinerary(html).contains(ITEM));
            assertTrue(food(html).contains("Rule-based") || !food(html).contains(HEADER));
        }
    }

    @Test
    void maliciousExampleIsEscapedAndJavascriptLinksAreDropped() throws Exception {
        String html = render(fixture("plan-result-v12-malicious.json"), "10.70.0.5");
        String tabs = tab(html, "hotels", "budget");
        assertFalse(tabs.contains("<script>alert"), "script tag must be escaped");
        assertTrue(tabs.contains("&lt;script&gt;alert(7)&lt;/script&gt;Hotel Example"));
        assertTrue(tabs.contains("&lt;script&gt;alert(11)&lt;/script&gt;Bistro"));
        assertTrue(tabs.contains("&lt;script&gt;alert(14)&lt;/script&gt;Walk"));
        assertFalse(tabs.contains("<img src=x"), "img payload must be escaped");
        assertFalse(html.toLowerCase().contains("javascript:"), "javascript: URL rendered");
        // the items are still labelled
        assertTrue(count(tabs, ITEM) >= 3);
    }

    @Test
    void noInlineScriptOrStyleInTheLabelledTabs() throws Exception {
        String html = render(fixture("plan-result-v12.json"), "10.70.0.6");
        String t = tab(html, "hotels", "budget");
        assertFalse(Pattern.compile("<script(?![^>]*\\bsrc=)[^>]*>").matcher(t).find());
        assertFalse(Pattern.compile("\\sstyle=\"").matcher(t).find());
        assertFalse(Pattern.compile("\\son[a-z]+=\"").matcher(t).find());
    }
}
