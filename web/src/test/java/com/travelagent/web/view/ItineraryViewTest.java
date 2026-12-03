package com.travelagent.web.view;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.travelagent.web.client.AgentJson;
import com.travelagent.web.config.AppProperties;
import com.travelagent.web.contract.PlanResult;
import com.travelagent.web.security.LinkPolicy;
import java.io.InputStream;
import java.util.List;
import org.junit.jupiter.api.Test;

/** Meal rows in the day plan: slot placement, the straight-line wording and the "none within walking distance" text. */
class ItineraryViewTest {

    private final LinkHelper links = new LinkHelper(new LinkPolicy(new AppProperties.Links(List.of(), List.of(), List.of())));

    private static JsonNode tree() throws Exception {
        try (InputStream in = ItineraryViewTest.class.getResourceAsStream("/fixtures/plan-result-v14.json")) {
            return AgentJson.lenient().readTree(in);
        }
    }

    private ItineraryView view(JsonNode root) throws Exception {
        return ItineraryView.of(AgentJson.lenient().treeToValue(root, PlanResult.class), links);
    }

    private static String kinds(ItineraryView.DayRows d) {
        StringBuilder sb = new StringBuilder();
        for (ItineraryView.Row r : d.rows()) {
            sb.append(r.meal() != null ? "M:" + r.meal().label() : "I:" + r.item().timeOfDay()).append(' ');
        }
        return sb.toString().trim();
    }

    @Test
    void lunchAndDinnerRowsSitAfterTheirTimeSlots() throws Exception {
        ItineraryView v = view(tree());
        // day 1: AFTERNOON, EVENING items, a lunch and a no-restaurant dinner. No MORNING/MIDDAY: lunch goes before the
        // first afternoon item, dinner after the last afternoon/evening item.
        assertEquals("M:Lunch I:AFTERNOON I:EVENING", kinds(v.day(0))); // the empty dinner slot is a note, not a row (A11.3c)
        // day 2: MORNING only, lunch after it
        assertEquals("I:MORNING M:Lunch", kinds(v.day(1)));
        // day 3 has no meals at all
        assertEquals("I:MORNING", kinds(v.day(2)));
    }

    @Test
    void midDayItemsPullLunchAfterThem() throws Exception {
        JsonNode root = tree();
        ObjectNode day = (ObjectNode) root.get("itinerary").get("days").get(1);
        ArrayNode items = (ArrayNode) day.get("items");
        ObjectNode mid = items.get(0).deepCopy();
        mid.put("id", "d2i2").put("time_of_day", "MIDDAY").put("title", "Market");
        items.add(mid);
        ObjectNode eve = items.get(0).deepCopy();
        eve.put("id", "d2i3").put("time_of_day", "EVENING").put("title", "Show");
        items.add(eve);
        ((ArrayNode) day.get("meals")).add(AgentJson.lenient().createObjectNode().put("slot", "DINNER")
                .put("restaurant_id", "r3").put("walk_minutes", 5));
        assertEquals("I:MORNING I:MIDDAY M:Lunch I:EVENING M:Dinner", kinds(view(root).day(1)));
    }

    @Test
    void mealTextSaysStraightLineEstimateAndNamesTheNearItem() throws Exception {
        ItineraryView v = view(tree());
        ItineraryView.MealRow lunch = v.day(0).rows().get(0).meal();
        assertEquals("Lunch: Example Lebanese Kitchen, about 8 min walk from Stroll through Place des Vosges "
                + "(straight-line estimate)", lunch.text());
        assertNotNull(lunch.mapLink());
        assertFalse(lunch.none());
        assertTrue(v.day(1).rows().get(1).meal().text().contains("about 14 min walk from Louvre Museum highlights"));
    }

    @Test
    void emptyRestaurantIdIsCountedAndNotARow() throws Exception {
        ItineraryView v = view(tree());
        assertEquals(1, v.noRestaurantDays());
        assertTrue(v.day(0).rows().stream().noneMatch(r -> r.meal() != null && "Dinner".equals(r.meal().label())));
        assertTrue(v.noRestaurantNote().contains("On 1 day(s) no researched restaurant is within walking distance"));
    }

    @Test
    void olderPayloadsWithoutMealsGiveOnlyItems() throws Exception {
        for (String f : new String[] {"plan-result.json", "plan-result-v12.json"}) {
            try (InputStream in = ItineraryViewTest.class.getResourceAsStream("/fixtures/" + f)) {
                PlanResult p = AgentJson.lenient().readValue(in, PlanResult.class);
                ItineraryView v = ItineraryView.of(p, links);
                v.days().forEach(d -> d.rows().forEach(r -> assertNotNull(r.item())));
            }
        }
        assertEquals(ItineraryView.EMPTY, ItineraryView.of(null, links));
        assertTrue(ItineraryView.EMPTY.day(3).rows().isEmpty());
    }

    @Test
    void danglingRestaurantIdIsSkippedAndHostileSlotsAreIgnored() throws Exception {
        JsonNode root = tree();
        ArrayNode meals = (ArrayNode) root.get("itinerary").get("days").get(1).get("meals");
        ((ObjectNode) meals.get(0)).put("restaurant_id", "does-not-exist");
        meals.add(AgentJson.lenient().createObjectNode().put("slot", "<script>").put("restaurant_id", "r3"));
        assertEquals("I:MORNING", kinds(view(root).day(1)));
    }
}
