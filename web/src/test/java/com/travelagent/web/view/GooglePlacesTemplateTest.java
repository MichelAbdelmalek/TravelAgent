package com.travelagent.web.view;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.travelagent.web.AbstractWebTest;
import com.travelagent.web.client.AgentJson;
import com.travelagent.web.contract.PlanResult;
import java.nio.file.Path;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpSession;

/** Google places (contract 1.23) on the web page and the print view, through the real Thymeleaf pipeline. */
class GooglePlacesTemplateTest extends AbstractWebTest {

    private static final AtomicInteger IP = new AtomicInteger(1);

    private static ObjectNode example(String file) throws Exception {
        return (ObjectNode) AgentJson.lenient().readTree(Path.of("..", "contracts", "examples", file).toFile());
    }

    private static PlanResult plan(ObjectNode root) throws Exception {
        return AgentJson.lenient().treeToValue(root, PlanResult.class);
    }

    private String render(ObjectNode root, String path) throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of("t1", "Jane Traveler"));
        when(client.result(id)).thenReturn(Optional.of(plan(root)));
        return mvc.perform(get("/plans/" + id + path).session(owner).with(remoteAddr("10.88.0." + IP.getAndIncrement())))
                .andExpect(status().isOk()).andReturn().getResponse().getContentAsString();
    }

    private static ObjectNode firstHotelGoogle(ObjectNode root) {
        return (ObjectNode) root.get("hotels").get("city_stays").get(0).get("google_hotels").get(0).get("google");
    }

    @Test
    void hotelsShowGoogleBlockWithAttribution() throws Exception {
        for (String path : new String[] {"", "/print"}) {
            String html = render(example("plan_result_1_23.json"), path);
            assertTrue(html.contains("Real hotels from Google"), path);
            assertTrue(html.contains("Example Google Hotel 1"), path);
            assertTrue(html.contains("4.4 / 5"), path);
            assertTrue(html.contains("(812 reviews)"), path);
            assertTrue(html.contains("Summarized with Gemini"), path);
            assertTrue(html.contains("Read reviews on Google Maps"), path);
            assertTrue(html.contains("Report this summary"), path);
            assertTrue(html.contains("Sample of reviews"), path);
            assertTrue(html.contains("A. Reviewer"), path);
            assertTrue(html.contains("Data from Google Maps"), path);
        }
    }

    @Test
    void googleRestaurantRowsHaveNoAiLabel() throws Exception {
        String html = render(example("plan_result_1_23.json"), "");
        int a = html.indexOf("Example Google Kitchen 1");
        assertTrue(a > 0);
        String row = html.substring(a, html.indexOf("</tr>", a));
        assertFalse(row.contains("AI-suggested"), row);
        assertTrue(row.contains("Data from Google Maps"), row);
    }

    @Test
    void placeWithoutSummaryShowsNoSummaryBlock() throws Exception {
        ObjectNode root = example("plan_result_1_23.json");
        ObjectNode g = firstHotelGoogle(root);
        g.putNull("review_summary");
        g.set("excerpts", AgentJson.lenient().createArrayNode());
        ((ObjectNode) root.get("hotels").get("city_stays").get(0)).set("google_hotels",
                AgentJson.lenient().createArrayNode().add(root.get("hotels").get("city_stays").get(0)
                        .get("google_hotels").get(0)));
        String html = render(root, "");
        int a = html.indexOf("Real hotels from Google");
        int b = html.indexOf("</details>", a);
        String block = html.substring(a, b > a ? b : html.length());
        assertFalse(block.contains("Summarized with Gemini"), block);
        assertFalse(block.contains("Report this summary"), block);
        assertTrue(block.contains("Example Google Hotel 1"));
    }

    @Test
    void placesToVisitShowsTopAndGems() throws Exception {
        for (String path : new String[] {"", "/print"}) {
            String html = render(example("plan_result_1_23.json"), path);
            assertTrue(html.contains("Places to visit"), path);
            assertTrue(html.contains("Top attractions"), path);
            assertTrue(html.contains("Hidden gems"), path);
            assertTrue(html.contains("Example Museum") && html.contains("Example Hidden Garden"), path);
        }
    }

    @Test
    void reviewMarkupIsEscaped() throws Exception {
        for (String path : new String[] {"", "/print"}) {
            ObjectNode root = example("plan_result_1_23.json");
            ObjectNode g = firstHotelGoogle(root);
            ((ObjectNode) g.get("excerpts").get(0)).put("text", "<script>alert(1)</script><b>x</b>");
            ((ObjectNode) g.get("review_summary")).put("text", "<script>alert(2)</script><b>y</b>");
            String html = render(root, path);
            assertTrue(html.contains("&lt;script&gt;alert(1)"), path);
            assertTrue(html.contains("&lt;script&gt;alert(2)"), path);
            assertFalse(html.contains("<script>alert"), path);
            assertFalse(html.contains("<b>x"), path);
            assertFalse(html.contains("<b>y"), path);
        }
    }

    @Test
    void offPolicyLinkNotRendered() throws Exception {
        ObjectNode root = example("plan_result_1_23.json");
        ObjectNode g = firstHotelGoogle(root);
        ((ObjectNode) g.get("review_summary").get("reviews_link")).put("url", "https://evil.example/reviews");
        String html = render(root, "");
        assertFalse(html.contains("evil.example"));
        int a = html.indexOf("Example Google Hotel 1");
        String card = html.substring(a, html.indexOf("Example Google Hotel 2", a));
        assertFalse(card.contains("Summarized with Gemini"), "summary needs text, disclosure and both links");
        assertFalse(card.contains("Read reviews on Google Maps"));
        assertTrue(card.contains("Sample of reviews"), "excerpts are independent of the summary");
    }

    @Test
    void offPolicyMapsLinkIsDropped() throws Exception {
        ObjectNode root = example("plan_result_1_23.json");
        ((ObjectNode) firstHotelGoogle(root).get("maps_link")).put("url", "https://evil.example/m");
        assertFalse(render(root, "").contains("evil.example"));
    }

    @Test
    void flagOffOutputHasNoGoogleStrings() throws Exception {
        for (String path : new String[] {"", "/print"}) {
            String html = render(example("plan_result_1_22.json"), path);
            for (String s : new String[] {"Real hotels from Google", "Places to visit", "Data from Google Maps",
                    "Summarized with Gemini", "Sample of reviews", "Hidden gems"}) {
                assertFalse(html.contains(s), path + " " + s);
            }
        }
    }

    @Test
    void googleHotelCardShowsBookingLink() throws Exception {
        for (String path : new String[] {"", "/print"}) {
            String html = render(example("plan_result_1_23.json"), path);
            int a = html.indexOf("Example Google Hotel 1");
            String card = html.substring(a, html.indexOf("Example Google Hotel 2", a));
            assertTrue(card.contains("booking.com"), path);
        }
    }

    @Test
    void headersDoNotContradictGoogleRows() throws Exception {
        String html = render(example("plan_result_1_23.json"), "");
        assertFalse(html.contains("They are not hotel recommendations"));
        assertFalse(html.contains("They are not verified restaurants"));
        assertTrue(html.contains("Real places come from Google Maps; area and AI suggestions below are not verified."));
        String old = render(example("plan_result_1_22.json"), "");
        assertTrue(old.contains("They are not hotel recommendations"));
        assertTrue(old.contains("They are not verified restaurants"));
        assertFalse(old.contains("Real places come from Google Maps"));
    }
}
