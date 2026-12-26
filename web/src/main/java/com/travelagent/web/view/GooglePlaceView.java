package com.travelagent.web.view;

import java.util.List;

/**
 * Presentation model of the Google facts of one place (contract 1.23). Built only by {@link LinkHelper#google};
 * every link in it already passed the link policy and the Google host check. The summary is null unless its text,
 * disclosure and both links are all present and valid. Fixed labels are ours, never agent text.
 */
public record GooglePlaceView(
        String rating,
        String reviews,
        String price,
        LinkView maps,
        Summary summary,
        List<Excerpt> excerpts) {

    public static final String SUMMARY_REVIEWS_LABEL = "Read reviews on Google Maps";
    public static final String SUMMARY_FLAG_LABEL = "Report this summary";
    public static final String EXCERPTS_HEADING = "Sample of reviews";
    public static final String ATTRIBUTION = "Data from Google Maps";

    public record Summary(String text, String disclosure, LinkView reviews, LinkView flag) {
    }

    public record Excerpt(String text, String author, LinkView authorLink) {
    }
}
