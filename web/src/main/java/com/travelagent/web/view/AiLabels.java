package com.travelagent.web.view;

import com.travelagent.web.contract.PlanResult;
import java.util.List;

/**
 * Labelling rules for AI-written content and rough budget figures (contract 1.2), exposed to templates as
 * {@code ai}. Every method is null-safe: contract 1.0/1.1 JSON has none of these fields.
 */
public final class AiLabels {

    public static final String HEADER_BADGE = "AI-written, verify";
    public static final String RULES_BADGE = "Rule-based";
    public static final String ITEM_BADGE = "AI-suggested, may not exist, verify";
    public static final String ROUGH_BADGE = "Rough estimate";
    public static final String INCOMPLETE_BADGE = "Incomplete";
    public static final String MD_PREFIX = "> AI-written, verify.";
    public static final String MD_ITEM_MARK = "[AI]";

    public static final String ITINERARY_NOTE = "The day-by-day plan was written by an AI model from your dates and "
            + "preferences. It is not verified: check opening days, hours, prices and travel times before you go.";
    public static final String DINING_NOTE = "Food ideas were written by an AI model. They are not verified "
            + "restaurants: check menus for your diet and tell staff about allergies.";
    public static final String HOTELS_NOTE = "Area suggestions were written by an AI model. They are not hotel "
            + "recommendations: compare places and prices with the search links.";
    public static final String NOT_ESTIMATED_REASON = "no estimate was possible from the data available";
    public static final String INCOMPLETE_NOTE = "Some costs could not be estimated, so the total is lower than the "
            + "real cost. The difference below is not a saving.";

    private static final String AI_DRAFT = "AI_DRAFT";

    public boolean isAiDraft(String contentOrigin) {
        return AI_DRAFT.equals(contentOrigin);
    }

    public String headerBadge(String contentOrigin) {
        return isAiDraft(contentOrigin) ? HEADER_BADGE : RULES_BADGE;
    }

    public boolean isAi(Boolean aiGenerated) {
        return Boolean.TRUE.equals(aiGenerated);
    }

    public boolean isAi(PlanResult.Restaurant r) {
        return r != null && (Boolean.TRUE.equals(r.aiGenerated()) || "AI_SUGGESTION".equals(r.source()));
    }

    // ---- contract 1.4: per-place verification

    public static final String NOT_FOUND_TEXT = "Could not be confirmed on OpenStreetMap or an official site, "
            + "please check before you go";
    public static final String OSM_ATTRIBUTION = "\u00a9 OpenStreetMap contributors (ODbL)";

    public boolean isVerified(PlanResult.PlaceVerification v) {
        return v != null && "VERIFIED".equals(v.status());
    }

    public static final String DISTRICT_TEXT = "District, explore on foot";

    /** Contract 1.7: a generic district name ("Old Town"): neutral badge, not "may not exist". */
    public boolean isDistrict(PlanResult.PlaceVerification v) {
        return v != null && "DISTRICT".equals(v.status());
    }

    public boolean isNotFound(PlanResult.PlaceVerification v) {
        return v != null && "NOT_FOUND".equals(v.status());
    }

    /** The per-item "AI-suggested" note stays unless the place was found in an independent source. */
    public boolean showItemNote(boolean aiFlag, PlanResult.PlaceVerification v) {
        return aiFlag && !isVerified(v) && !isDistrict(v);
    }

    public boolean showItemNote(Boolean aiFlag, PlanResult.PlaceVerification v) {
        return showItemNote(isAi(aiFlag), v);
    }

    public boolean showItemNote(PlanResult.Restaurant r) {
        return isAi(r) && !isVerified(r == null ? null : r.verification()) && !isDistrict(r.verification());
    }

    /** True when a check actually ran for at least one of the places (status VERIFIED or NOT_FOUND). */
    public static boolean anyChecked(java.util.Collection<PlanResult.PlaceVerification> all) {
        return all != null && all.stream().anyMatch(v -> v != null && v.status() != null
                && !"UNCHECKED".equals(v.status()) && !"DISTRICT".equals(v.status()));
    }

    public boolean osmItinerary(PlanResult.ItinerarySection s) {
        List<PlanResult.PlaceVerification> l = new java.util.ArrayList<>();
        if (s != null && s.days() != null) {
            s.days().stream().filter(java.util.Objects::nonNull).forEach(d -> {
                if (d.items() != null) {
                    d.items().stream().filter(java.util.Objects::nonNull).forEach(i -> l.add(i.verification()));
                }
            });
        }
        return anyChecked(l);
    }

    public boolean osmDining(PlanResult.DiningSection s) {
        List<PlanResult.PlaceVerification> l = new java.util.ArrayList<>();
        if (s != null && s.restaurants() != null) {
            s.restaurants().stream().filter(java.util.Objects::nonNull).forEach(r -> l.add(r.verification()));
        }
        return anyChecked(l);
    }

    public boolean osmHotels(PlanResult.HotelSection s) {
        List<PlanResult.PlaceVerification> l = new java.util.ArrayList<>();
        if (s != null && s.cityStays() != null) {
            s.cityStays().stream().filter(java.util.Objects::nonNull).forEach(c -> {
                if (c.recommendations() != null) {
                    c.recommendations().stream().filter(java.util.Objects::nonNull)
                            .forEach(h -> l.add(h.verification()));
                }
            });
        }
        return anyChecked(l);
    }

    /** The place check of the itinerary item a lean item was kept from (null when unknown or generic free time). */
    public PlanResult.PlaceVerification itemVerification(PlanResult plan, String sourceItemId) {
        if (plan == null || plan.itinerary() == null || plan.itinerary().days() == null || sourceItemId == null) {
            return null;
        }
        for (var d : plan.itinerary().days()) {
            if (d.items() == null) {
                continue;
            }
            for (var it : d.items()) {
                if (sourceItemId.equals(it.id())) {
                    return it.verification();
                }
            }
        }
        return null;
    }

    /** Lean list: "free" only for an item that is not a transfer or meal and has cost 0 (contract 1.7). */
    public boolean isFreeItem(PlanResult.LeanItem i) {
        return i != null && !Boolean.TRUE.equals(i.neutral()) && i.estimatedCost() != null
                && i.estimatedCost().amount() != null && i.estimatedCost().amount().signum() == 0;
    }

    public boolean isNotPriced(PlanResult.LeanItem i) {
        return i != null && Boolean.TRUE.equals(i.notPriced());
    }

    public boolean intercityAtRisk(PlanResult.BudgetSection b) {
        return b != null && Boolean.TRUE.equals(b.intercityAtRisk());
    }

    public boolean isRough(PlanResult.BudgetLine l) {
        return l != null && ("COST_TABLE".equals(l.estimateKind()) || "DISTANCE".equals(l.estimateKind()));
    }

    public boolean isIncomplete(PlanResult.BudgetSection b) {
        return b != null && "INCOMPLETE".equals(b.status());
    }

    public boolean hasNotEstimated(PlanResult.BudgetSection b) {
        return b != null && b.notEstimated() != null && !b.notEstimated().isEmpty();
    }

    public List<String> notEstimated(PlanResult.BudgetSection b) {
        return b == null || b.notEstimated() == null ? List.of() : b.notEstimated();
    }

    /** Label for a verify link, chosen by its kind so the wording never depends on model text. */
    public static String verifyLabel(String kind, String fallback) {
        if ("MAP".equals(kind)) {
            return "Check on Google Maps";
        }
        if ("SEARCH".equals(kind)) {
            return "Search the web";
        }
        return fallback;
    }
}
