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
}
