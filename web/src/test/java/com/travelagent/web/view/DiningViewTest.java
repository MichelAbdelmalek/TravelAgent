package com.travelagent.web.view;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.travelagent.web.client.AgentJson;
import com.travelagent.web.config.AppProperties;
import com.travelagent.web.contract.PlanResult;
import com.travelagent.web.security.LinkPolicy;
import java.io.InputStream;
import java.util.List;
import org.junit.jupiter.api.Test;

/** Dining tab model: meal-slot groups, menu block, sourced review points versus plain review links, price wording. */
class DiningViewTest {

    private final LinkHelper links = new LinkHelper(new LinkPolicy(new AppProperties.Links(List.of(), List.of(), List.of())));
    private final Fmt fmt = new Fmt();

    private static JsonNode tree() throws Exception {
        try (InputStream in = DiningViewTest.class.getResourceAsStream("/fixtures/plan-result-v14.json")) {
            return AgentJson.lenient().readTree(in);
        }
    }

    private DiningView view(JsonNode root) throws Exception {
        return DiningView.of(AgentJson.lenient().treeToValue(root, PlanResult.class), links, fmt);
    }

    @Test
    void groupsUnderDayLunchAndDinnerThenOtherOptions() throws Exception {
        DiningView v = view(tree());
        assertTrue(v.grouped());
        assertEquals(List.of("Day 1 lunch", "Day 2 lunch"), v.groups().stream().map(DiningView.Group::label).toList());
        DiningView.Entry first = v.groups().get(0).entries().get(0);
        assertEquals("r3", first.restaurant().id());
        assertTrue(first.walkText().startsWith("about 8 min walk from Stroll through Place des Vosges"));
        assertTrue(first.walkText().endsWith("(straight-line estimate)"));
    }

    @Test
    void unplacedRestaurantsGoUnderOtherOptions() throws Exception {
        JsonNode root = tree();
        ((ObjectNode) root.get("itinerary").get("days").get(1).get("meals").get(0)).put("restaurant_id", "");
        DiningView v = view(root);
        assertEquals(List.of("Day 1 lunch", DiningView.OTHER_OPTIONS),
                v.groups().stream().map(DiningView.Group::label).toList());
        assertEquals("ai_r1", v.groups().get(1).entries().get(0).restaurant().id());
    }

    @Test
    void noMealsKeepsTheFlatList() throws Exception {
        JsonNode root = tree();
        root.get("itinerary").get("days").forEach(d -> ((ObjectNode) d).remove("meals"));
        DiningView v = view(root);
        assertFalse(v.grouped());
        assertEquals(1, v.groups().size());
        assertNull(v.groups().get(0).label());
        assertEquals(2, v.groups().get(0).entries().size());
    }

    @Test
    void menuBlockHasSourceDishesAndPriceRange() throws Exception {
        DiningView.MenuView m = view(tree()).groups().get(0).entries().get(0).menu();
        assertNotNull(m);
        assertEquals("From the restaurant's menu page (2 Dec 2026)", m.heading());
        assertNotNull(m.source());
        assertEquals("Falafel plate", m.dishes().get(0).name());
        assertEquals("Vegan", m.dishes().get(0).fits());
        assertEquals("Dishes on the menu page cost about EUR 9.50 to EUR 18 (menu page read on 2 Dec 2026)", m.priceText());
        assertFalse(m.mentions().isEmpty());
    }

    @Test
    void mentionsOnlyWhenThereAreNoDishes() throws Exception {
        JsonNode root = tree();
        ObjectNode menu = (ObjectNode) root.get("dining").get("restaurants").get(0).get("menu");
        menu.putArray("dishes");
        menu.putNull("price_min");
        menu.putNull("price_max");
        DiningView.MenuView m = view(root).groups().get(0).entries().get(0).menu();
        assertTrue(m.dishes().isEmpty());
        assertEquals("Menu mentions: vegan falafel plate", m.mentions());
        assertNull(m.priceText());
    }

    @Test
    void emptyMenuIsDropped() throws Exception {
        JsonNode root = tree();
        ObjectNode menu = (ObjectNode) root.get("dining").get("restaurants").get(0).get("menu");
        menu.putArray("dishes");
        menu.putArray("mentions");
        menu.putNull("price_min");
        menu.putNull("price_max");
        assertNull(view(root).groups().get(0).entries().get(0).menu());
    }

    @Test
    void reviewPointsAreSourcedAndReviewLinksUseOurOwnLabel() throws Exception {
        DiningView.Entry e = view(tree()).groups().get(0).entries().get(0);
        assertEquals(1, e.reviews().size());
        assertEquals("Friendly staff", e.reviews().get(0).text());
        assertEquals("Blog", e.reviews().get(0).sourceTitle());
        assertNotNull(e.reviews().get(0).source());
        assertEquals("2 Dec 2026", e.reviews().get(0).date());
        assertEquals("Read reviews on www.tripadvisor.com", e.reviewLinks().get(0).label());
    }

    @Test
    void noReviewSectionWithoutSourcedPoints() throws Exception {
        JsonNode root = tree();
        ((ObjectNode) root.get("dining").get("restaurants").get(0)).putArray("review_points");
        DiningView.Entry e = view(root).groups().get(0).entries().get(0);
        assertTrue(e.reviews().isEmpty());
        assertEquals(1, e.reviewLinks().size());
    }

    @Test
    void olderPayloadsAndNullSectionRender() throws Exception {
        assertEquals(DiningView.EMPTY, DiningView.of(null, links, fmt));
        try (InputStream in = DiningViewTest.class.getResourceAsStream("/fixtures/plan-result.json")) {
            PlanResult p = AgentJson.lenient().readValue(in, PlanResult.class);
            DiningView v = DiningView.of(p, links, fmt);
            assertFalse(v.grouped());
        }
    }

    @Test
    void priceLevelUnknownReadsPriceNotListed() {
        assertEquals("Price not listed", fmt.priceLevel("UNKNOWN"));
        assertEquals("Moderate", fmt.priceLevel("MODERATE"));
        assertEquals("", fmt.priceLevel(null));
    }
}
