package com.travelagent.web.view;

import com.travelagent.web.contract.PlanResult;
import com.travelagent.web.security.HtmlSanitizerService;
import java.util.LinkedHashMap;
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

    public PlanViewSupport(Fmt fmt, LinkHelper links, HtmlSanitizerService md) {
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
        vars.put("flightView", plan == null ? null : FlightView.of(plan.flights(), links, fmt, FlightView.isRuleBased(plan)));
        return vars;
    }

    /** Names of travelers in ref order, joined for headers. */
    public String travelerSummary(Map<String, String> names) {
        if (names == null || names.isEmpty()) {
            return "";
        }
        return String.join(", ", new java.util.TreeMap<>(names).values());
    }
}
