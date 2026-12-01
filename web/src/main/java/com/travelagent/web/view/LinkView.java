package com.travelagent.web.view;

/**
 * A link that passed re-validation, ready to render.
 *
 * @param warning    "UNOFFICIAL" (visa link on a non-official domain), "UNVERIFIED" (not seen in a tool result) or null
 * @param unverified true when the agent could not verify that the link works / came from a source
 */
public record LinkView(
        String url,
        String label,
        String domain,
        String trust,
        String kind,
        boolean official,
        String warning,
        boolean unverified) {
}
