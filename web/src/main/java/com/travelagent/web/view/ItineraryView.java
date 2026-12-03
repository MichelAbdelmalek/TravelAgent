package com.travelagent.web.view;

import com.travelagent.web.contract.PlanResult;
import com.travelagent.web.contract.PlanResult.DayMeal;
import com.travelagent.web.contract.PlanResult.ItineraryDay;
import com.travelagent.web.contract.PlanResult.ItineraryItem;
import com.travelagent.web.contract.PlanResult.Restaurant;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Objects;

/**
 * Presentation model of the Itinerary tab (contract 1.4): the day's items with a lunch and a dinner row slotted
 * in. One {@link DayRows} per day of {@code itinerary.days()}, in the same order. Null-tolerant: payloads without
 * {@code meals} give plain item rows.
 */
public record ItineraryView(List<DayRows> days, int noRestaurantDays) {

    public static final String NO_RESTAURANT = "No researched restaurant within walking distance; see the dining tab";
    public static final ItineraryView EMPTY = new ItineraryView(List.of(), 0);

    public record DayRows(List<Row> rows) {
    }

    /** Exactly one of {@code item} / {@code meal} is set. */
    public record Row(ItineraryItem item, MealRow meal) {
    }

    /**
     * @param text      the full sentence, e.g. "Lunch: Cafe X, about 6 min walk from Louvre (straight-line estimate)"
     * @param mapLink   the restaurant's map link or null
     * @param none      deprecated (A11.3c): always false now; an empty slot is counted in
     *                  {@link ItineraryView#noRestaurantDays()} and shown once as a note, not as a row per day
     */
    public record MealRow(String label, String name, String text, LinkView mapLink, boolean none) {
    }

    /** The i-th entry belongs to the i-th day of the section; out-of-range gives an empty day. */
    public DayRows day(int index) {
        return index >= 0 && index < days.size() ? days.get(index) : new DayRows(List.of());
    }

    public static ItineraryView of(PlanResult plan, LinkHelper links) {
        if (plan == null || plan.itinerary() == null || plan.itinerary().days() == null) {
            return EMPTY;
        }
        Map<String, Restaurant> byId = new java.util.LinkedHashMap<>();
        if (plan.dining() != null && plan.dining().restaurants() != null) {
            plan.dining().restaurants().stream().filter(r -> r != null && r.id() != null)
                    .forEach(r -> byId.putIfAbsent(r.id(), r));
        }
        List<DayRows> out = new ArrayList<>();
        int noRestaurantDays = 0;
        for (ItineraryDay d : plan.itinerary().days()) {
            out.add(d == null ? new DayRows(List.of()) : dayRows(d, byId, links));
            if (d != null && hasEmptySlot(d)) {
                noRestaurantDays++;
            }
        }
        return new ItineraryView(out, noRestaurantDays);
    }

    /** True when the day has a lunch or dinner slot with no restaurant id (A11.3c). */
    private static boolean hasEmptySlot(ItineraryDay d) {
        if (d.meals() == null) {
            return false;
        }
        for (DayMeal m : d.meals()) {
            if (m != null && ("LUNCH".equals(m.slot()) || "DINNER".equals(m.slot()))
                    && (m.restaurantId() == null || m.restaurantId().isBlank())) {
                return true;
            }
        }
        return false;
    }

    /** The one-line note above the day list, or null (A11.3c). */
    public String noRestaurantNote() {
        return noRestaurantDays > 0 ? "On " + noRestaurantDays
                + " day(s) no researched restaurant is within walking distance of the plan; see the dining tab." : null;
    }

    private static DayRows dayRows(ItineraryDay d, Map<String, Restaurant> byId, LinkHelper links) {
        List<ItineraryItem> items = d.items() == null ? List.of()
                : d.items().stream().filter(Objects::nonNull).toList();
        MealRow lunch = meal(d, "LUNCH", "Lunch", byId, links);
        MealRow dinner = meal(d, "DINNER", "Dinner", byId, links);
        int n = items.size();
        int lunchAfter = lunchPosition(items);
        int dinnerAfter = Math.max(dinnerPosition(items), lunchAfter);
        List<Row> rows = new ArrayList<>();
        if (lunch != null && lunchAfter < 0) {
            rows.add(new Row(null, lunch));
        }
        if (dinner != null && dinnerAfter < 0) {
            rows.add(new Row(null, dinner));
        }
        for (int i = 0; i < n; i++) {
            rows.add(new Row(items.get(i), null));
            if (lunch != null && lunchAfter == i) {
                rows.add(new Row(null, lunch));
            }
            if (dinner != null && dinnerAfter == i) {
                rows.add(new Row(null, dinner));
            }
        }
        return new DayRows(rows);
    }

    /** Index of the item after which lunch goes (-1 = before the first item). */
    static int lunchPosition(List<ItineraryItem> items) {
        int mid = lastIndex(items, "MIDDAY");
        if (mid >= 0) {
            return mid;
        }
        int morning = lastIndex(items, "MORNING");
        if (morning >= 0) {
            return morning;
        }
        int firstAfternoon = firstIndex(items, "AFTERNOON");
        if (firstAfternoon >= 0) {
            return firstAfternoon - 1;
        }
        return items.size() / 2 - 1;
    }

    /** Index of the item after which dinner goes (the last AFTERNOON/EVENING item, else the end). */
    static int dinnerPosition(List<ItineraryItem> items) {
        int p = Math.max(lastIndex(items, "EVENING"), lastIndex(items, "AFTERNOON"));
        return p >= 0 ? p : items.size() - 1;
    }

    private static int lastIndex(List<ItineraryItem> items, String slot) {
        int idx = -1;
        for (int i = 0; i < items.size(); i++) {
            if (slot.equals(items.get(i).timeOfDay())) {
                idx = i;
            }
        }
        return idx;
    }

    private static int firstIndex(List<ItineraryItem> items, String slot) {
        for (int i = 0; i < items.size(); i++) {
            if (slot.equals(items.get(i).timeOfDay())) {
                return i;
            }
        }
        return -1;
    }

    private static MealRow meal(ItineraryDay d, String slot, String label, Map<String, Restaurant> byId,
                                LinkHelper links) {
        if (d.meals() == null) {
            return null;
        }
        for (DayMeal m : d.meals()) {
            if (m == null || !slot.equals(m.slot())) {
                continue;
            }
            if (m.restaurantId() == null || m.restaurantId().isBlank()) {
                return null; // collapsed into one note (A11.3c)
            }
            Restaurant r = byId.get(m.restaurantId());
            if (r == null || r.name() == null) {
                return null;
            }
            return new MealRow(label, r.name(), label + ": " + r.name() + walkSuffix(d, m),
                    links == null ? null : links.view(r.mapLink()), false);
        }
        return null;
    }

    /** ", about 6 min walk from Louvre (straight-line estimate)" (empty when the walk is not given). */
    static String walkSuffix(ItineraryDay d, DayMeal m) {
        String w = walkText(d, m);
        return w.isEmpty() ? "" : ", " + w;
    }

    /** "about 6 min walk from Louvre (straight-line estimate)" or "". */
    static String walkText(ItineraryDay d, DayMeal m) {
        if (m == null || m.walkMinutes() == null || m.walkMinutes() < 0) {
            return "";
        }
        String title = null;
        if (m.nearItemId() != null && d != null && d.items() != null) {
            title = d.items().stream().filter(i -> i != null && m.nearItemId().equals(i.id()))
                    .map(ItineraryItem::title).filter(t -> t != null && !t.isBlank()).findFirst().orElse(null);
        }
        return "about " + m.walkMinutes() + " min walk" + (title == null ? "" : " from " + title)
                + " (straight-line estimate)";
    }
}
