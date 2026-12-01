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
