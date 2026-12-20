package com.travelagent.web.view;

import com.travelagent.web.config.AppProperties;
import com.travelagent.web.contract.PlanResult;
import com.travelagent.web.security.HtmlSanitizerService;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.springframework.stereotype.Component;

/** Builds the template variables shared by the result page, the print page and the PDF export. */
@Component
public class PlanViewSupport {

    private static final AiLabels AI = new AiLabels();

    private final Fmt fmt;
    private final LinkHelper links;
    private final HtmlSanitizerService md;
    private final boolean replanEnabled;

    public PlanViewSupport(Fmt fmt, LinkHelper links, HtmlSanitizerService md, AppProperties props) {
        this.replanEnabled = props.fares().replanEnabled();
        this.fmt = fmt;
        this.links = links;
        this.md = md;
    }

    public Map<String, Object> variables(PlanResult plan, Map<String, String> names, UUID jobId) {
        Map<String, Object> vars = new LinkedHashMap<>();
        vars.put("plan", plan);
        vars.put("names", names == null ? Map.of() : names);
        vars.put("jobId", jobId == null ? null : jobId.toString());
        vars.put("travelerNames", travelerSummary(names));
        vars.put("fmt", fmt);
        vars.put("links", links);
        vars.put("md", md);
        vars.put("ai", AI);
        vars.put("visaView", VisaView.of(plan, names, jobId == null ? null : jobId.toString(), links, fmt));
        vars.put("diningView", DiningView.of(plan, links, fmt));
        vars.put("itineraryView", ItineraryView.of(plan, links));
        vars.put("warningGroups", warningGroups(plan));
        vars.put("replanEnabled", replanEnabled);
        vars.put("basedOnJobId", basedOn(plan));
        vars.put("flightView", plan == null ? null : FlightView.of(plan.flights(), links, fmt, FlightView.isRuleBased(plan), FlightView.destinationCountry(plan)));
        return vars;
    }

    /** The parent plan id, only when it parses as a UUID (anything else renders no line). */
    static String basedOn(PlanResult plan) {
        if (plan == null || plan.basedOnJobId() == null) {
            return null;
        }
        try {
            return UUID.fromString(plan.basedOnJobId()).toString();
        } catch (IllegalArgumentException e) {
            return null;
        }
    }

    /** One group of notices, shown under one heading. */
    public record WarningGroup(String title, List<PlanResult.Warning> warnings) {
    }

    private static final List<String> GROUP_ORDER =
            List.of("General", "Visa and documents", "Flights", "Stays", "Itinerary", "Food", "Budget");

    /** The tab a notice belongs to, from its code (codes are server constants, never model text). */
    static String groupOf(String code) {
        String c = code == null ? "" : code.toUpperCase(java.util.Locale.ROOT);
        if (c.startsWith("VISA") || c.startsWith("ENTRY") || c.startsWith("FUNDS") || c.startsWith("PASSPORT") || c.startsWith("MINOR")) {
            return "Visa and documents";
        }
        if (c.startsWith("FLIGHT") || c.contains("PRICE")) {
            return "Flights";
        }
        if (c.startsWith("HOTELS") || c.endsWith("_HOTELS")) {
            return "Stays";
        }
        if (c.startsWith("ITINERARY") || c.endsWith("_ITINERARY")) {
            return "Itinerary";
        }
        if (c.startsWith("DINING") || c.endsWith("_DINING")) {
            return "Food";
        }
        if (c.startsWith("BUDGET")) {
            return "Budget";
        }
        return "General";
    }

    /** Notices grouped by tab and de-duplicated by code (the first message of a code wins), in a fixed tab order. */
    public static List<WarningGroup> warningGroups(PlanResult plan) {
        if (plan == null || plan.overview() == null || plan.overview().warnings() == null) {
            return List.of();
        }
        Map<String, Map<String, PlanResult.Warning>> byGroup = new LinkedHashMap<>();
        for (PlanResult.Warning w : plan.overview().warnings()) {
            if (w == null) {
                continue;
            }
            String key = w.code() == null ? "" + System.identityHashCode(w) : w.code();
            byGroup.computeIfAbsent(groupOf(w.code()), k -> new LinkedHashMap<>()).putIfAbsent(key, w);
        }
        List<WarningGroup> out = new java.util.ArrayList<>();
        for (String g : GROUP_ORDER) {
            Map<String, PlanResult.Warning> m = byGroup.get(g);
            if (m != null) {
                out.add(new WarningGroup(g, List.copyOf(m.values())));
            }
        }
        return out;
    }

    /** Names of travelers in ref order, joined for headers. */
    public String travelerSummary(Map<String, String> names) {
        if (names == null || names.isEmpty()) {
            return "";
        }
        return String.join(", ", new java.util.TreeMap<>(names).values());
    }
}
