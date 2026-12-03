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
    void eventItemGetsAnEventBadgeAndTheOrganisersPageButNeverTheAiLabel() throws Exception {
        String html = render(fixture("plan-result-v18.json"), "10.70.0.11");
        String it = itinerary(html);
        int a = it.indexOf("Example festival days");
        assertTrue(a > 0, "the event item is shown");
        String li = it.substring(it.lastIndexOf("<li", a), it.indexOf("</li>", a));
        assertTrue(li.contains(">Event<"), "neutral Event badge: " + li);
        assertTrue(li.contains("Organiser's page"), li);
        assertTrue(li.contains("href=\"https://www.example.org/events\""), li);
        assertFalse(li.contains(ITEM), "an event is not an AI suggestion: " + li);
        assertFalse(li.contains("Official"), "no Official badge for a non-government host");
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

    // ------------------------------------------------------------------ contract 1.4

    private static String plain(String html) {
        return html.replaceAll("(?s)<[^>]*>", " ").replaceAll("\\s+", " ").replace("&#169;", "\u00a9");
    }

    @Test
    void verifiedPlacesDropTheAiNoteAndShowTheOsmBadgeWithALink() throws Exception {
        String html = render(fixture("plan-result-v14.json"), "10.81.0.1");
        String food = food(html);
        String rest = food.substring(food.indexOf("Example Lebanese Kitchen"), food.indexOf("Example Vegetarian Bistro"));
        assertTrue(rest.contains("place-verified"), rest);
        assertTrue(plain(rest).contains("Found on OpenStreetMap 2 Dec 2026"), plain(rest));
        assertTrue(rest.contains("href=\"https://www.openstreetmap.org/node/1\""));
        assertFalse(rest.contains("Not an official site"), "the OSM evidence link carries no warning badge (A11.1a)");
        assertTrue(rest.contains("openstreetmap.org"), "the domain is still shown");
        assertFalse(rest.contains(ITEM_TEXT));
        // the unchecked AI restaurant keeps today's AI label
        assertTrue(food.contains("<span class=\"badge text-bg-warning ai-item-badge\">" + ITEM_TEXT + "</span>"));
        // verified itinerary item has the badge, the unchecked AI item keeps its label
        String it = itinerary(html);
        assertTrue(it.contains("place-verified"));
        assertTrue(it.contains(ITEM_TEXT));
        assertTrue(it.contains("Mo-Su 09:00-18:00 (per OpenStreetMap, 2026-12-02)"));
    }

    @Test
    void osmEvidenceLinkHasNoWarningBadge() throws Exception {
        String it = itinerary(render(fixture("plan-result-v14.json"), "10.81.0.7"));
        int from = 0;
        int seen = 0;
        while ((from = it.indexOf("place-verified", from)) >= 0) {
            int end = it.indexOf("</li>", from);
            assertFalse(it.substring(from, end).contains("text-bg-warning"), it.substring(from, end));
            from = end;
            seen++;
        }
        assertTrue(seen >= 1);
    }

    @Test
    void emptyMealSlotsCollapseIntoOneNote() throws Exception {
        PlanResult p;
        try (InputStream in = ItineraryDiningHotelsTemplateTest.class.getResourceAsStream("/fixtures/plan-result-v14.json")) {
            JsonNode root = AgentJson.lenient().readTree(in);
            for (JsonNode d : root.get("itinerary").get("days")) {
                var meals = ((ObjectNode) d).putArray("meals");
                meals.addObject().put("slot", "LUNCH").put("restaurant_id", "");
                meals.addObject().put("slot", "DINNER").put("restaurant_id", "");
            }
            p = AgentJson.lenient().treeToValue(root, PlanResult.class);
        }
        String it = itinerary(render(p, "10.81.0.8"));
        assertEquals(0, count(it, "No researched restaurant within walking distance; see the dining tab"));
        assertEquals(1, count(it, "no researched restaurant is within walking distance of the plan"));
    }

    @Test
    void notFoundPlacesStayInThePlanWithAClearWarning() throws Exception {
        String h = hotels(render(fixture("plan-result-v14.json"), "10.81.0.2"));
        assertTrue(h.contains("Hotel Example Bastille"), "the place is kept");
        assertTrue(plain(h).contains("Could not be confirmed on OpenStreetMap or an official site, please check before you go"));
        assertTrue(h.contains("place-notfound"));
        assertTrue(h.contains("Found on OpenStreetMap"), "the other hotel is verified");
        assertTrue(h.contains(ITEM_TEXT), "NOT_FOUND keeps the AI label");
    }

    @Test
    void hotelSectionNoteSaysPricesCannotBeVerifiedForFree() throws Exception {
        String h = plain(hotels(render(fixture("plan-result-v14.json"), "10.81.0.3")));
        assertTrue(h.contains("live prices and availability cannot be verified for free"), h);
        assertTrue(h.contains("Indicative"));
    }

    @Test
    void osmAttributionAppearsOnlyInTabsWithCheckedPlaces() throws Exception {
        String html = render(fixture("plan-result-v14.json"), "10.81.0.4");
        for (String t : new String[] {hotels(html), itinerary(html), food(html)}) {
            assertTrue(plain(t).contains("\u00a9 OpenStreetMap contributors (ODbL)"), t);
            assertTrue(t.contains("href=\"https://www.openstreetmap.org/copyright\""));
        }
        String old = render(fixture("plan-result-v12.json"), "10.81.0.5");
        for (String t : new String[] {hotels(old), itinerary(old), food(old)}) {
            assertFalse(t.contains("OpenStreetMap contributors"), "no check ran, no attribution");
            assertFalse(t.contains("place-verified") || t.contains("place-notfound"));
        }
    }

    @Test
    void uncheckedStatusKeepsTodaysLabelAndShowsNoAttribution() throws Exception {
        PlanResult p = AgentJson.lenient().treeToValue(unchecked(), PlanResult.class);
        String html = render(p, "10.81.0.6");
        for (String t : new String[] {hotels(html), itinerary(html), food(html)}) {
            assertFalse(t.contains("OpenStreetMap contributors"), t);
            assertFalse(t.contains("place-verified") || t.contains("place-notfound"));
        }
        assertTrue(count(food(html), ITEM) == 2, "both restaurants keep the per-item AI note");
    }

    private static JsonNode unchecked() throws Exception {
        try (InputStream in = ItineraryDiningHotelsTemplateTest.class.getResourceAsStream("/fixtures/plan-result-v14.json")) {
            JsonNode root = AgentJson.lenient().readTree(in);
            setUnchecked(root);
            // the verified restaurant is AI too, so make it comparable
            ((ObjectNode) root.get("dining").get("restaurants").get(0)).put("ai_generated", true);
            return root;
        }
    }

    private static void setUnchecked(JsonNode n) {
        if (n.isObject()) {
            ObjectNode o = (ObjectNode) n;
            if (o.has("status") && o.has("checked_on")) {
                o.put("status", "UNCHECKED");
            }
        }
        n.forEach(ItineraryDiningHotelsTemplateTest::setUnchecked);
    }

    @Test
    void dietEvidenceIsShownAsGivenAndNeverAsCertification() throws Exception {
        String food = food(render(fixture("plan-result-v14.json"), "10.81.0.7"));
        assertTrue(plain(food).contains("OSM: diet:vegan=yes"));
        assertTrue(food.contains("Allergies and strict diets"), "diet caution note stays");
        assertFalse(plain(food).toLowerCase().contains("certified halal"));
        assertFalse(plain(food).toLowerCase().contains("certified vegan"));
    }

    @Test
    void menuBlockShowsSourceDishesQuoteAndPriceRange() throws Exception {
        String food = food(render(fixture("plan-result-v14.json"), "10.81.0.8"));
        String p = plain(food);
        assertTrue(p.replace("&#39;", "'").contains("From the restaurant's menu page (2 Dec 2026)"), p);
        assertTrue(food.contains("href=\"https://cafe.example/menu\""));
        assertTrue(p.contains("Falafel plate") && p.contains("Fits: Vegan"));
        assertTrue(food.contains("<blockquote") && p.contains("Falafel plate (vegan) 12.50"));
        assertTrue(p.contains("Dishes on the menu page cost about EUR 9.50 to EUR 18"));
        assertFalse(p.contains("Menu mentions"), "mentions only when there are no dishes");
    }

    @Test
    void reviewerSectionOnlyWithSourcedPointsOtherwiseReviewLinks() throws Exception {
        String food = food(render(fixture("plan-result-v14.json"), "10.81.0.9"));
        String p = plain(food);
        assertEquals(1, count(food, "What reviewers say"));
        assertTrue(p.contains("Friendly staff") && p.contains("Source: Blog"), p);
        assertTrue(food.contains("href=\"https://blog.example/cafe\""));
        assertTrue(p.contains("Read reviews on www.tripadvisor.com"));

        JsonNode root = AgentJson.lenient().valueToTree(fixture("plan-result-v14.json"));
        ((ObjectNode) root.get("dining").get("restaurants").get(0)).putArray("review_points");
        String f2 = food(render(AgentJson.lenient().treeToValue(root, PlanResult.class), "10.81.0.10"));
        assertFalse(f2.contains("What reviewers say"));
        assertTrue(plain(f2).contains("Read reviews on www.tripadvisor.com"));
    }

    @Test
    void noRatingIsRenderedFromResearchAndUnknownPriceReadsPriceNotListed() throws Exception {
        JsonNode root = AgentJson.lenient().valueToTree(fixture("plan-result-v14.json"));
        ((ObjectNode) root.get("dining").get("restaurants").get(0)).putNull("rating");
        String food = food(render(AgentJson.lenient().treeToValue(root, PlanResult.class), "10.81.0.11"));
        // the rating cell stays empty, nothing is derived from menu or review text
        assertTrue(Pattern.compile("<td></td>").matcher(food).find());
        assertFalse(food.contains("4.5"));
        assertTrue(plain(food).contains("Price not listed"));
        assertFalse(food.contains(">Unknown<"));
    }

    @Test
    void diningTabIsGroupedUnderDayMeals() throws Exception {
        String food = food(render(fixture("plan-result-v14.json"), "10.81.0.12"));
        assertTrue(food.contains(">Day 1 lunch<") && food.contains(">Day 2 lunch<"));
        assertTrue(plain(food).contains("about 8 min walk from Stroll through Place des Vosges (straight-line estimate)"));
        String old = food(render(fixture("plan-result-v12.json"), "10.81.0.13"));
        assertFalse(old.contains("ta-meal-group"), "no meals: flat list as before");
    }

    @Test
    void itineraryShowsMealRowsInSlotWithTheStraightLineWording() throws Exception {
        String it = itinerary(render(fixture("plan-result-v14.json"), "10.81.0.14"));
        String p = plain(it);
        assertTrue(p.contains("Lunch: Example Lebanese Kitchen, about 8 min walk from Stroll through Place des Vosges (straight-line estimate)"), p);
        assertFalse(p.contains("Dinner: No researched restaurant"), p);
        assertTrue(p.contains("On 1 day(s) no researched restaurant is within walking distance of the plan; see the dining tab."), p);
        assertTrue(it.indexOf("Lunch: Example") < it.indexOf("Stroll through Place des Vosges</strong>"),
                "lunch before the first afternoon item");
    }

    @Test
    void hostileNewFieldsAreEscaped() throws Exception {
        String html = render(fixture("plan-result-v14-malicious.json"), "10.81.0.15");
        String tabs = tab(html, "hotels", "budget");
        assertFalse(tabs.contains("<script>alert(4"), "script must be escaped");
        assertFalse(tabs.contains("<img src=x"), "img must be escaped");
        assertFalse(tabs.toLowerCase().contains("javascript:"));
        assertFalse(tabs.contains("onmouseover=\"alert"), "attribute break-out");
        assertTrue(tabs.contains("&lt;script&gt;alert(41)&lt;/script&gt;OSM: diet:halal=yes"));
        assertTrue(tabs.contains("&lt;script&gt;alert(41)&lt;/script&gt;quote"));
        assertTrue(tabs.contains("&lt;script&gt;alert(41)&lt;/script&gt;review"));
    }

    @Test
    void coverageNoteAndTransferItemRender() throws Exception {
        try (InputStream in = ItineraryDiningHotelsTemplateTest.class.getResourceAsStream("/fixtures/plan-result-v12.json")) {
            JsonNode root = AgentJson.lenient().readTree(in);
            ((ObjectNode) root.get("hotels").get("city_stays").get(0)).put("coverage_note",
                    "No AI suggestions for Paris this time. Use the areas and search links below.");
            ObjectNode item = (ObjectNode) root.get("itinerary").get("days").get(0).get("items").get(0);
            item.put("item_kind", "TRANSFER");
            item.put("title", "Train Berlin to Munich (about 578 km)");
            item.put("description", "Rough planning figure; check times and fares on Deutsche Bahn.");
            String html = render(AgentJson.lenient().treeToValue(root, PlanResult.class), "10.72.0.1");
            assertTrue(hotels(html).contains("No AI suggestions for Paris this time."));
            String it = itinerary(html);
            assertTrue(it.contains("bi-train-front") && it.contains("Transfer, rough planning figure"));
            assertTrue(it.contains("Train Berlin to Munich (about 578 km)"));
        }
    }
}
