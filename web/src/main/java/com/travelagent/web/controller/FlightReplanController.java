package com.travelagent.web.controller;

import com.travelagent.web.client.AgentServiceClient;
import com.travelagent.web.client.AgentServiceException;
import com.travelagent.web.config.AppProperties;
import com.travelagent.web.contract.PlanAccepted;
import com.travelagent.web.session.JobOwnershipRegistry;
import com.travelagent.web.session.JobOwnershipRegistry.OwnedJob;
import jakarta.servlet.http.HttpServletResponse;
import jakarta.servlet.http.HttpSession;
import java.util.UUID;
import java.util.regex.Pattern;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Controller;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.web.servlet.ModelAndView;

/**
 * "Plan with this flight" (contract 1.21). POST only, CSRF enforced by Spring Security, ownership checked before the agent
 * is called, behind {@code app.fares.replan-enabled}. The new job inherits the traveller names by a copy of the ref-to-name
 * map in this registry only; the map is never sent to the agent. Nothing about names, dates or prices is logged.
 */
@Controller
public class FlightReplanController {

    private static final Logger log = LoggerFactory.getLogger(FlightReplanController.class);
    private static final Pattern PICK_ID = Pattern.compile("^fp_[1-9][0-9]?$");

    private final PlanAccess access;
    private final AgentServiceClient client;
    private final JobOwnershipRegistry registry;
    private final boolean enabled;

    public FlightReplanController(PlanAccess access, AgentServiceClient client, JobOwnershipRegistry registry,
                                  AppProperties props) {
        this.access = access;
        this.client = client;
        this.registry = registry;
        this.enabled = props.fares().replanEnabled();
    }

    @PostMapping("/plans/{id}/picks/{pickId}/replan")
    public ModelAndView replan(@PathVariable String id, @PathVariable String pickId, HttpSession session,
                               HttpServletResponse response) {
        response.setHeader("Cache-Control", "no-store");
        if (!enabled) {
            throw new ResponseStatusException(HttpStatus.NOT_FOUND);
        }
        OwnedJob job = access.require(id, session);
        if (pickId == null || !PICK_ID.matcher(pickId).matches()) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST);
        }
        PlanAccepted accepted;
        UUID newId;
        try {
            accepted = client.replanFromPick(job.jobId(), pickId);
            newId = UUID.fromString(accepted.jobId());
        } catch (AgentServiceException.NotFound e) {
            return error(HttpStatus.NOT_FOUND, "Not found", "This plan is no longer available.");
        } catch (AgentServiceException.RateLimited e) {
            return error(HttpStatus.TOO_MANY_REQUESTS, "Too many requests", "Please wait a little and try again.");
        } catch (RuntimeException e) {
            log.warn("replan failed: {}", e.getClass().getSimpleName());
            return error(HttpStatus.SERVICE_UNAVAILABLE, "Service busy",
                    "The planning service is busy right now. Please try again in a few minutes.");
        }
        registry.register(job.ownerToken(), newId, job.refToName());
        ModelAndView redirect = new ModelAndView("redirect:/plans/" + newId + "/status");
        redirect.setStatus(HttpStatus.SEE_OTHER);
        return redirect;
    }

    private static ModelAndView error(HttpStatus status, String title, String message) {
        ModelAndView mav = new ModelAndView("error");
        mav.setStatus(status);
        mav.addObject("status", status.value());
        mav.addObject("title", title);
        mav.addObject("message", message);
        mav.addObject("correlationId", null);
        return mav;
    }
}
