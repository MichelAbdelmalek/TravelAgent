package com.travelagent.web.security;

import com.travelagent.web.config.AppProperties;
import com.travelagent.web.contract.Link;
import com.travelagent.web.view.LinkView;
import java.net.URI;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Optional;
import java.util.Set;
import java.util.regex.Pattern;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;

/**
 * Re-validates every link coming from the agent service and recomputes its trust class itself (a Java port of
 * the Python classifier). The server-provided trust value is never believed.
 *
 * <ul>
 *   <li>http/https only, host present, no userinfo, no IP-literal or single-label host, at most 2048 chars</li>
 *   <li>suffix matching on whole labels, so {@code vfsglobal.com.evil.io} and {@code gov-uk.com} are not official</li>
 *   <li>punycode (xn--) hosts are never classified as official</li>
 * </ul>
 */
@Component
public class LinkPolicy {

    public enum Trust { GOVERNMENT, AUTHORIZED_PROVIDER, COMMERCIAL, UNKNOWN }

    public static final int MAX_URL_LENGTH = 2048;

    static final List<String> DEFAULT_GOVERNMENT = List.of(
            "gov.uk", "state.gov", "travel.state.gov", "ceac.state.gov", "esta.cbp.dhs.gov", "cbp.gov",
            "canada.ca", "homeaffairs.gov.au", "immigration.govt.nz", "europa.eu", "who.int", "cdc.gov",
            "admin.ch", "diplo.de", "gc.ca");
    static final List<String> DEFAULT_PROVIDERS = List.of(
            "vfsglobal.com", "tlscontact.com", "blsinternational.com", "iatatravelcentre.com");
    static final List<String> DEFAULT_COMMERCIAL = List.of(
            "google.com", "booking.com", "skyscanner.com", "skyscanner.net", "kayak.com", "momondo.com", "cheapflights.com", "expedia.com",
            "kiwi.com", "roame.travel", "aviasales.com", "amadeus.com",
            "tripadvisor.com", "passportindex.org");

    private static final Set<String> GOV_SECOND_LEVEL = Set.of("gov", "gouv", "gob", "go", "govt");
    /** Look-alike short domains that happen to match the "go.<cc>" pattern. */
    private static final Set<String> NOT_GOV = Set.of("go.to", "go.me", "go.tv", "go.ly", "go.gl");
    private static final Pattern IPV4 = Pattern.compile("^\\d{1,3}(\\.\\d{1,3}){3}$");

    private final List<String> government;
    private final List<String> providers;
    private final List<String> commercial;

    @Autowired
    public LinkPolicy(AppProperties props) {
        this(props.links());
    }

    public LinkPolicy(AppProperties.Links links) {
        this.government = merge(DEFAULT_GOVERNMENT, links == null ? List.of() : links.government());
        this.providers = merge(DEFAULT_PROVIDERS, links == null ? List.of() : links.providers());
        this.commercial = merge(DEFAULT_COMMERCIAL, links == null ? List.of() : links.commercial());
    }

    private static List<String> merge(List<String> defaults, List<String> configured) {
        Set<String> out = new LinkedHashSet<>();
        defaults.forEach(d -> out.add(d.toLowerCase(Locale.ROOT)));
        configured.forEach(d -> {
            if (d != null && !d.isBlank()) {
                out.add(d.trim().toLowerCase(Locale.ROOT));
            }
        });
        return List.copyOf(out);
    }

    /** Validates and normalizes a URL; empty when it must not be rendered as a link. */
    public Optional<URI> validate(String raw) {
        if (raw == null) {
            return Optional.empty();
        }
        String url = raw.trim();
        if (url.isEmpty() || url.length() > MAX_URL_LENGTH
                || url.chars().anyMatch(c -> Character.isISOControl(c) || Character.isWhitespace(c))
                || url.indexOf('"') >= 0 || url.indexOf('<') >= 0 || url.indexOf('>') >= 0) {
            return Optional.empty();
        }
        URI uri;
        try {
            uri = new URI(url);
        } catch (java.net.URISyntaxException e) {
            return Optional.empty();
        }
        String scheme = uri.getScheme();
        if (scheme == null || !(scheme.equalsIgnoreCase("http") || scheme.equalsIgnoreCase("https"))) {
            return Optional.empty();
        }
        String host = uri.getHost();
        if (host == null || uri.getUserInfo() != null || !uri.isAbsolute()) {
            return Optional.empty();
        }
        host = host.toLowerCase(Locale.ROOT);
        if (host.contains(":") || host.startsWith("[") || IPV4.matcher(host).matches() || !host.contains(".")) {
            return Optional.empty();
        }
        return Optional.of(uri);
    }

    public Trust classify(String host) {
        if (host == null || host.isBlank()) {
            return Trust.UNKNOWN;
        }
        String h = host.toLowerCase(Locale.ROOT);
        if (h.endsWith(".")) {
            h = h.substring(0, h.length() - 1);
        }
        String[] labels = h.split("\\.");
        for (String label : labels) {
            if (label.startsWith("xn--")) {
                return Trust.UNKNOWN;
            }
        }
        if (matchesAny(h, government) || isGovPattern(h, labels)) {
            return Trust.GOVERNMENT;
        }
        if (matchesAny(h, providers)) {
            return Trust.AUTHORIZED_PROVIDER;
        }
        if (matchesAny(h, commercial)) {
            return Trust.COMMERCIAL;
        }
        return Trust.UNKNOWN;
    }

    private static boolean isGovPattern(String host, String[] labels) {
        for (String bad : NOT_GOV) {
            if (host.equals(bad) || host.endsWith("." + bad)) {
                return false;
            }
        }
        int n = labels.length;
        if (n >= 2 && labels[n - 1].equals("gov")) {
            return true;
        }
        if (n >= 2 && labels[n - 1].length() == 2 && GOV_SECOND_LEVEL.contains(labels[n - 2])) {
            return true;
        }
        return suffix(host, "gc.ca") || suffix(host, "admin.ch") || suffix(host, "europa.eu")
                || suffix(host, "diplo.de");
    }

    private static boolean matchesAny(String host, List<String> domains) {
        for (String d : domains) {
            if (suffix(host, d)) {
                return true;
            }
        }
        return false;
    }

    private static boolean suffix(String host, String domain) {
        return host.equals(domain) || host.endsWith("." + domain);
    }

    public static boolean isOfficial(Trust trust) {
        return trust == Trust.GOVERNMENT || trust == Trust.AUTHORIZED_PROVIDER;
    }

    /**
     * Builds the renderable view of a link, or empty if the URL is unsafe.
     *
     * @param visaContext true for links in the visa section: non-official domains get an UNOFFICIAL warning
     */
    public Optional<LinkView> toView(Link link, boolean visaContext) {
        if (link == null) {
            return Optional.empty();
        }
        Optional<URI> valid = validate(link.url());
        if (valid.isEmpty()) {
            return Optional.empty();
        }
        URI uri = valid.get();
        String host = uri.getHost().toLowerCase(Locale.ROOT);
        Trust trust = classify(host);
        boolean official = isOfficial(trust);
        String kind = link.kind();
        String cs = link.checkStatus();
        // Contract 1.4/1.6: FAILED (legacy), UNREACHABLE, BROKEN and BLOCKED mark a link. Older payloads (no check_status)
        // keep the old rule.
        boolean unverified = "FAILED".equals(cs)
                || (cs == null && Boolean.FALSE.equals(link.verified()) && Boolean.FALSE.equals(link.fromTool()));

        String warning = null;
        if (visaContext && !official && !"MAP".equals(kind) && !"DIRECTIONS".equals(kind)) {
            warning = "UNOFFICIAL";
        } else if (Boolean.FALSE.equals(link.fromTool())) {
            warning = "UNVERIFIED";
        }
        String checkLabel = null;
        if (unverified || "UNREACHABLE".equals(cs)) {
            checkLabel = LinkView.LABEL_UNREACHABLE;
        } else if ("BROKEN".equals(cs)) {
            checkLabel = LinkView.LABEL_BROKEN;
        } else if ("BLOCKED".equals(cs) && trust != Trust.AUTHORIZED_PROVIDER) {
            checkLabel = LinkView.LABEL_BLOCKED; // an authorized provider is link-only: no badge for it
        }
        return Optional.of(new LinkView(uri.toASCIIString(), cleanLabel(link.label(), host), host,
                trust.name(), kind, official, warning, "UNREACHABLE".equals(cs) || unverified, checkLabel));
    }

    static String cleanLabel(String label, String fallback) {
        if (label == null || label.isBlank()) {
            return fallback;
        }
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < label.length() && sb.length() < 120; i++) {
            char c = label.charAt(i);
            sb.append(Character.isISOControl(c) ? ' ' : c);
        }
        String out = sb.toString().strip();
        return out.isEmpty() ? fallback : out;
    }

    public List<LinkView> toViews(List<Link> links, boolean visaContext) {
        List<LinkView> out = new ArrayList<>();
        if (links != null) {
            for (Link l : links) {
                toView(l, visaContext).ifPresent(out::add);
            }
        }
        return out;
    }
}
