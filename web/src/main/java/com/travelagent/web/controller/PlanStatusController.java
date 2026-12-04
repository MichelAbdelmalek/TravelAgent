package com.travelagent.web.controller;

import com.travelagent.web.client.AgentServiceClient;
import com.travelagent.web.client.AgentServiceException;
import com.travelagent.web.contract.PlanStatus;
import com.travelagent.web.session.JobOwnershipRegistry;
import com.travelagent.web.session.JobOwnershipRegistry.OwnedJob;
import com.travelagent.web.view.Fmt;
import jakarta.servlet.http.HttpSession;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import org.springframework.context.MessageSource;
import org.springframework.http.CacheControl;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.stereotype.Controller;
import org.springframework.ui.Model;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;

/** Progress page and its JSON feed. Only a sanitized subset of the agent status is exposed to the browser. */
@Controller
public class PlanStatusController {

    private static final Set<String> JOB_STATUSES =
            Set.of("QUEUED", "RUNNING", "SUCCEEDED", "PARTIAL", "FAILED", "CANCELLED", "AWAITING_INPUT");
    private static final Set<String> AGENT_STATUSES =
            Set.of("PENDING", "RUNNING", "SUCCEEDED", "FAILED", "SKIPPED", "FALLBACK");
    private static final Set<String> AGENT_NAMES = Set.of("PLANNER", "VISA", "FLIGHTS", "HOTELS", "ITINERARY",
            "DINING", "ESSENTIALS", "BUDGET", "SYNTHESIZER");

    private final AgentServiceClient client;
    private final PlanAccess access;
    private final JobOwnershipRegistry registry;
    private final MessageSource messages;

    public PlanStatusController(AgentServiceClient client, PlanAccess access, JobOwnershipRegistry registry,
                                MessageSource messages) {
        this.client = client;
        this.access = access;
        this.registry = registry;
        this.messages = messages;
    }

    @GetMapping("/plans/{id}/status")
    public String page(@PathVariable String id, HttpSession session, Model model) {
        OwnedJob job = access.require(id, session);
        model.addAttribute("jobId", job.jobId().toString());
        return "status";
    }

    @GetMapping(value = "/plans/{id}/status.json", produces = MediaType.APPLICATION_JSON_VALUE)
    public ResponseEntity<Map<String, Object>> json(@PathVariable String id, HttpSession session) {
        OwnedJob job = access.require(id, session);
        PlanStatus status;
        try {
            status = client.status(job.jobId());
        } catch (AgentServiceException.NotFound e) {
            registry.remove(job.jobId());
            throw new ResourceNotFoundException();
        } catch (AgentServiceException e) {
            Map<String, Object> body = new LinkedHashMap<>();
            body.put("error", "unavailable");
            return ResponseEntity.status(HttpStatus.SERVICE_UNAVAILABLE)
                    .cacheControl(CacheControl.noStore()).body(body);
        }

        String jobStatus = JOB_STATUSES.contains(status.status()) ? status.status() : "RUNNING";
        List<Map<String, Object>> agents = new ArrayList<>();
        if (status.agents() != null) {
            for (PlanStatus.AgentProgress a : status.agents()) {
                if (a.name() == null || !AGENT_NAMES.contains(a.name())) {
                    continue;
                }
                String agentStatus = AGENT_STATUSES.contains(a.status()) ? a.status() : "PENDING";
                Map<String, Object> m = new LinkedHashMap<>();
                m.put("name", a.name());
                m.put("label", messages.getMessage("agent.name." + a.name(), null, Fmt.humanize(a.name()),
                        Locale.ENGLISH));
                m.put("status", agentStatus);
                m.put("message", mapMessage(a.message(), agentStatus));
                agents.add(m);
            }
        }

        boolean ok = status.finishedOk();
        boolean bad = status.finishedBad();
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("status", jobStatus);
        body.put("progress_pct", clampPct(status.progressPct(), ok));
        body.put("agents", agents);
        body.put("done", ok || bad);
        body.put("failed", bad);
        if (status.awaitingInput()) {
            // built from the owned job id only; no agent data (the question object) reaches the browser
            body.put("question_url", "/plans/" + job.jobId() + "/question");
        }
        body.put("redirect", "/plans/" + job.jobId());
        return ResponseEntity.ok().cacheControl(CacheControl.noStore()).body(body);
    }

    private String mapMessage(String serverMessage, String agentStatus) {
        String fallback = switch (agentStatus) {
            case "RUNNING" -> "Working on it";
            case "SUCCEEDED" -> "Done";
            case "FAILED" -> "Could not complete; a simpler version will be used";
            case "FALLBACK" -> "Using search links instead";
            case "SKIPPED" -> "Skipped";
            default -> "Waiting";
        };
        if (serverMessage == null || serverMessage.isBlank()) {
            return fallback;
        }
        String slug = serverMessage.toLowerCase(Locale.ROOT).replaceAll("[^a-z0-9]+", "_").replaceAll("^_|_$", "");
        if (slug.length() > 60) {
            slug = slug.substring(0, 60);
        }
        return messages.getMessage("status.message." + slug, null, fallback, Locale.ENGLISH);
    }

    private static int clampPct(Integer pct, boolean done) {
        if (done) {
            return 100;
        }
        return pct == null ? 0 : Math.max(0, Math.min(99, pct));
    }
}
