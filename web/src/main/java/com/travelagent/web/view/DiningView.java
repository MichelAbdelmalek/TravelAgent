package com.travelagent.web.view;

import com.travelagent.web.contract.PlanResult;
import com.travelagent.web.contract.PlanResult.DayMeal;
import com.travelagent.web.contract.PlanResult.ItineraryDay;
import com.travelagent.web.contract.PlanResult.Restaurant;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

/**
 * Presentation model of the Food tab (contract 1.4): restaurants grouped under "Day N lunch/dinner" from the
 * itinerary meal slots, menu and sourced review blocks, and fixed price wording. Null-tolerant for every new
 * field (older payloads render as the flat list), and no rating is ever derived from menu or review research.
 */
public record DiningView(boolean grouped, List<Group> groups) {

    public static final String OTHER_OPTIONS = "Other options";
    public static final DiningView EMPTY = new DiningView(false, List.of());

    public record Group(String label, List<Entry> entries) {
    }

    /** One restaurant row. {@code walkText} is set for restaurants placed in a meal slot. */
    public record Entry(
            Restaurant restaurant,
            String walkText,
            MenuView menu,
            List<ReviewView> reviews,
            List<LinkView> reviewLinks,
            LinkView osm) {
    }

    public record DishView(String name, String fits, String quote) {
    }

    public record MenuView(String heading, LinkView source, List<DishView> dishes, String mentions,
                           String priceText) {
    }

    public record ReviewView(String text, LinkView source, String sourceTitle, String date) {
    }

    public static DiningView of(PlanResult plan, LinkHelper links, Fmt fmt) {
        if (plan == null || plan.dining() == null || plan.dining().restaurants() == null) {
            return EMPTY;
        }
        List<Restaurant> all = plan.dining().restaurants().stream().filter(Objects::nonNull).toList();
        Map<String, Restaurant> byId = new LinkedHashMap<>();
        all.forEach(r -> {
            if (r.id() != null) {
                byId.putIfAbsent(r.id(), r);
            }
        });
        List<Group> groups = new ArrayList<>();
        Set<Restaurant> placed = new LinkedHashSet<>();
        if (plan.itinerary() != null && plan.itinerary().days() != null) {
            List<ItineraryDay> days = plan.itinerary().days().stream().filter(Objects::nonNull)
                    .sorted(Comparator.comparing(d -> d.dayNumber() == null ? Integer.MAX_VALUE : d.dayNumber()))
                    .toList();
            for (ItineraryDay d : days) {
                if (d.meals() == null) {
                    continue;
                }
                for (String slot : List.of("LUNCH", "DINNER")) {
                    for (DayMeal m : d.meals()) {
                        if (m == null || !slot.equals(m.slot()) || m.restaurantId() == null
                                || m.restaurantId().isBlank()) {
                            continue;
                        }
                        Restaurant r = byId.get(m.restaurantId());
                        if (r == null) {
                            continue;
                        }
                        String label = "Day " + (d.dayNumber() == null ? "" : d.dayNumber() + " ")
                                + ("LUNCH".equals(slot) ? "lunch" : "dinner");
                        groups.add(new Group(label,
                                List.of(entry(r, ItineraryView.walkText(d, m), links, fmt))));
                        placed.add(r);
                    }
                }
            }
        }
        if (groups.isEmpty()) {
            return new DiningView(false, List.of(new Group(null,
                    all.stream().map(r -> entry(r, "", links, fmt)).toList())));
        }
        List<Entry> others = all.stream().filter(r -> !placed.contains(r))
                .map(r -> entry(r, "", links, fmt)).toList();
        if (!others.isEmpty()) {
            groups.add(new Group(OTHER_OPTIONS, others));
        }
        return new DiningView(true, groups);
    }

    private static Entry entry(Restaurant r, String walk, LinkHelper links, Fmt fmt) {
        List<ReviewView> reviews = new ArrayList<>();
        if (r.reviewPoints() != null) {
            for (PlanResult.ReviewPoint p : r.reviewPoints()) {
                if (p == null || p.text() == null || p.text().isBlank()) {
                    continue;
                }
                LinkView src = links.source(p.source(), false);
                String title = p.source() == null || p.source().title() == null ? "" : p.source().title();
                if (title.isBlank() && src != null) {
                    title = src.domain();
                }
                reviews.add(new ReviewView(p.text(), src, title,
                        p.source() == null ? "" : fmt.date(p.source().accessedAt())));
            }
        }
        return new Entry(r, walk, menu(r.menu(), links, fmt), reviews, links.reviewLinks(r.reviewLinks()),
                r.verification() == null ? null : links.osm(r.verification()));
    }

    private static MenuView menu(PlanResult.RestaurantMenu m, LinkHelper links, Fmt fmt) {
        if (m == null) {
            return null;
        }
        List<DishView> dishes = new ArrayList<>();
        for (PlanResult.MenuDish d : m.dishes()) {
            if (d != null && d.name() != null && !d.name().isBlank()) {
                dishes.add(new DishView(d.name(), d.fits() == null ? "" : fmt.join(d.fits().stream()
                        .map(Fmt::humanize).toList()), d.quote()));
            }
        }
        List<String> ment = m.mentions().stream().filter(x -> x != null && !x.isBlank()).toList();
        boolean hasMin = m.priceMin() != null && m.priceMin().amount() != null;
        boolean hasMax = m.priceMax() != null && m.priceMax().amount() != null;
        String date = m.source() == null ? "" : fmt.date(m.source().accessedAt());
        String price = null;
        if (hasMin && hasMax) {
            price = "Dishes on the menu page cost about " + fmt.money(m.priceMin()) + " to " + fmt.money(m.priceMax());
        } else if (hasMin || hasMax) {
            price = "Dishes on the menu page cost about " + fmt.money(hasMin ? m.priceMin() : m.priceMax());
        }
        if (price != null && !date.isEmpty()) {
            price += " (menu page read on " + date + ")";
        }
        if (dishes.isEmpty() && ment.isEmpty() && price == null) {
            return null;
        }
        return new MenuView("From the restaurant's menu page" + (date.isEmpty() ? "" : " (" + date + ")"),
                links.source(m.source(), false), dishes,
                ment.isEmpty() ? "" : "Menu mentions: " + String.join("; ", ment), price);
    }
}
