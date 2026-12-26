package com.travelagent.web.view;

import com.travelagent.web.contract.Link;
import com.travelagent.web.contract.PlanResult;
import com.travelagent.web.security.LinkPolicy;
import java.util.List;
import org.springframework.stereotype.Component;

/**
 * Template-facing wrapper around {@link LinkPolicy} (exposed as {@code links}). Every method returns null /
 * an empty list for links that fail validation, so templates simply render nothing for them.
 */
@Component
public class LinkHelper {

    private final LinkPolicy policy;

    public LinkHelper(LinkPolicy policy) {
        this.policy = policy;
    }

    /** A link outside the visa section. */
    public LinkView view(Link link) {
        return policy.toView(link, false).orElse(null);
    }

    /**
     * Verify links on AI-suggested items, validated like every other link and relabelled by kind
     * ("Check on Google Maps" / "Search the web").
     */
    public List<LinkView> verify(List<Link> links) {
        return policy.toViews(links, false).stream()
                .map(v -> new LinkView(v.url(), AiLabels.verifyLabel(v.kind(), v.label()), v.domain(), v.trust(),
                        v.kind(), v.official(), v.warning(), v.unverified(), v.checkLabel()))
                .toList();
    }

    /** The OpenStreetMap page of a verified place, labelled by us (the agent's label is not used). */
    public LinkView osm(PlanResult.PlaceVerification v) {
        if (v == null || v.osmLink() == null) {
            return null;
        }
        Link l = v.osmLink();
        return policy.toView(new Link(l.url(), "View on OpenStreetMap", "INFO", l.domain(), l.trust(), l.fromTool(),
                l.verified(), l.checkStatus()), false).orElse(null);
    }

    /** Fixed attribution link shown next to "(c) OpenStreetMap contributors (ODbL)". */
    public LinkView osmCopyright() {
        return policy.toView(new Link("https://www.openstreetmap.org/copyright", "OpenStreetMap copyright", "INFO",
                "www.openstreetmap.org", "UNKNOWN", true, true), false).orElse(null);
    }

    /** "Read reviews on example.com": label built from the validated host, never from agent text. */
    public List<LinkView> reviewLinks(List<Link> links) {
        return policy.toViews(links, false).stream()
                .map(v -> new LinkView(v.url(), "Read reviews on " + v.domain(), v.domain(), v.trust(), v.kind(),
                        v.official(), v.warning(), v.unverified(), v.checkLabel()))
                .toList();
    }

    /** A link inside the visa section (non-official domains are flagged). */
    public LinkView visa(Link link) {
        return policy.toView(link, true).orElse(null);
    }

    public List<LinkView> all(List<Link> links) {
        return policy.toViews(links, false);
    }

    public List<LinkView> allVisa(List<Link> links) {
        return policy.toViews(links, true);
    }

    /** A source citation rendered as a link, labelled with its title. */
    public LinkView source(PlanResult.Source source, boolean visaContext) {
        if (source == null) {
            return null;
        }
        Link link = new Link(source.url(), source.title(), "INFO", source.domain(), source.trust(), true, null);
        return policy.toView(link, visaContext).orElse(null);
    }

    public List<LinkView> sources(List<PlanResult.Source> sources, boolean visaContext) {
        if (sources == null) {
            return List.of();
        }
        return sources.stream().map(s -> source(s, visaContext)).filter(java.util.Objects::nonNull).toList();
    }

    // ---- Google places (contract 1.23)

    /** A link to a Google page: it must pass the link policy AND point at google.com or a subdomain of it. */
    private LinkView googleLink(Link link, String label) {
        if (link == null) {
            return null;
        }
        LinkView v = policy.toView(link, false).orElse(null);
        if (v == null || v.domain() == null) {
            return null;
        }
        if (v.url() == null || !v.url().regionMatches(true, 0, "https://", 0, 8)) {
            return null;
        }
        String host = v.domain().toLowerCase(java.util.Locale.ROOT);
        if (!host.equals("google.com") && !host.endsWith(".google.com")) {
            return null;
        }
        return label == null ? v : new LinkView(v.url(), label, v.domain(), v.trust(), v.kind(), v.official(),
                v.warning(), v.unverified(), v.checkLabel());
    }

    /** Presentation model of the Google facts of one place, or null when there are none. */
    public GooglePlaceView google(PlanResult.GooglePlaceFacts g) {
        if (g == null) {
            return null;
        }
        String rating = g.rating() == null ? null
                : g.rating().setScale(1, java.math.RoundingMode.HALF_UP).toPlainString() + " / 5";
        String reviews = g.reviewCount() == null ? null : "(" + String.format(java.util.Locale.ENGLISH, "%,d",
                g.reviewCount()) + (g.reviewCount() == 1 ? " review)" : " reviews)");
        String price = g.priceLevel() == null || g.priceLevel().isBlank() ? null : new Fmt().priceLevel(g.priceLevel());
        GooglePlaceView.Summary summary = null;
        PlanResult.GoogleReviewSummary rs = g.reviewSummary();
        if (rs != null && rs.text() != null && !rs.text().isBlank() && rs.disclosure() != null
                && !rs.disclosure().isBlank()) {
            LinkView rl = googleLink(rs.reviewsLink(), GooglePlaceView.SUMMARY_REVIEWS_LABEL);
            LinkView fl = googleLink(rs.flagLink(), GooglePlaceView.SUMMARY_FLAG_LABEL);
            if (rl != null && fl != null) {
                summary = new GooglePlaceView.Summary(rs.text(), rs.disclosure(), rl, fl);
            }
        }
        List<GooglePlaceView.Excerpt> ex = new java.util.ArrayList<>();
        for (PlanResult.ReviewExcerpt e : g.excerpts()) {
            if (e != null && e.text() != null && !e.text().isBlank()) {
                ex.add(new GooglePlaceView.Excerpt(e.text(), e.author(), googleLink(e.authorLink(), null)));
            }
        }
        return new GooglePlaceView(rating, reviews, price, googleLink(g.mapsLink(), null), summary, ex);
    }
}
