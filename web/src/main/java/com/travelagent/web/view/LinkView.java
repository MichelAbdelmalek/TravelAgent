package com.travelagent.web.view;

/**
 * A link that passed re-validation, ready to render.
 *
 * @param warning    "UNOFFICIAL" (visa link on a non-official domain), "UNVERIFIED" (not seen in a tool result) or null
 * @param unverified true when the agent could not verify that the link works / came from a source
 * @param checkLabel the fixed text of the link-check badge (contract 1.6: unreachable, not found, blocked) or null
 */
public record LinkView(
        String url,
        String label,
        String domain,
        String trust,
        String kind,
        boolean official,
        String warning,
        boolean unverified,
        String checkLabel) {

    /** Fixed badge texts of the link check (A8.4). Never built from agent text. */
    public static final String LABEL_UNREACHABLE = "Link did not respond when checked";
    public static final String LABEL_BROKEN = "Page not found when checked";
    public static final String LABEL_BLOCKED = "Site does not allow automatic checks; open it yourself";
}
