package com.travelagent.web.controller;

import com.travelagent.web.client.AgentServiceClient;
import com.travelagent.web.client.AgentServiceException;
import com.travelagent.web.config.AppProperties;
import com.travelagent.web.contract.FareBookLink;
import com.travelagent.web.contract.PlanResult;
import com.travelagent.web.security.LinkPolicy;
import com.travelagent.web.session.JobOwnershipRegistry;
import com.travelagent.web.session.JobOwnershipRegistry.OwnedJob;
import com.travelagent.web.view.PlanViewSupport;
import jakarta.servlet.http.HttpServletResponse;
import jakarta.servlet.http.HttpSession;
import java.net.URI;
import java.util.List;
import java.util.Locale;
import java.util.Optional;
import java.util.regex.Pattern;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Controller;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.web.servlet.ModelAndView;
import org.springframework.web.servlet.view.RedirectView;

/**
 * "Book" on a Duffel fare pick (contract 1.18). POST only, CSRF enforced by Spring Security, ownership checked before
 * the agent is called. The agent returns a hosted checkout link; this class re-validates it (https, no port, no userinfo,
 * host on the configured allowlist) and answers 303. The URL is never logged, stored or put in a message.
 */
@Controller
public class FareBookController {

    private static final Pattern PICK_ID = Pattern.compile("^fp_[1-9][0-9]?$");

    private final PlanAccess access;
    private final PlanLoader loader;
    private final PlanViewSupport support;
    private final AgentServiceClient client;
    private final JobOwnershipRegistry registry;
    private final LinkPolicy linkPolicy;
    private final List<String> bookHosts;

    public FareBookController(PlanAccess access, PlanLoader loader, PlanViewSupport support, AgentServiceClient client,
                              JobOwnershipRegistry registry, LinkPolicy linkPolicy, AppProperties props) {
        this.access = access;
        this.loader = loader;
        this.support = support;
        this.client = client;
        this.registry = registry;
        this.linkPolicy = linkPolicy;
        this.bookHosts = props.fares().bookHosts().stream().map(h -> h.trim().toLowerCase(Locale.ROOT)).toList();
    }

    @PostMapping("/plans/{id}/fares/{pickId}/book")
    public ModelAndView book(@PathVariable String id, @PathVariable String pickId, HttpSession session,
                             HttpServletResponse response) {
        response.setHeader("Cache-Control", "no-store");
        response.setHeader("Referrer-Policy", "no-referrer");
        OwnedJob job = access.require(id, session);
        if (pickId == null || !PICK_ID.matcher(pickId).matches()) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST);
        }
        FareBookLink link;
        try {
            link = client.fareBookLink(job.jobId(), pickId);
        } catch (AgentServiceException.Conflict e) {
            return planWithNotice(job, "expired");
        } catch (AgentServiceException.RateLimited e) {
            return tooMany();
        } catch (AgentServiceException.NotFound e) {
            // The agent also answers 404 for a live job when the pick is not in the plan: keep the job, show the notice.
            return planWithNotice(job, "unavailable");
        } catch (AgentServiceException e) {
            return planWithNotice(job, "unavailable");
        }
        Optional<URI> target = link == null ? Optional.empty() : checked(link.url());
        if (target.isEmpty()) {
            return planWithNotice(job, "unavailable");
        }
        RedirectView view = new RedirectView(target.get().toASCIIString());
        view.setStatusCode(HttpStatus.SEE_OTHER);
        view.setExposeModelAttributes(false);
        view.setContextRelative(false);
        return new ModelAndView(view);
    }

    private Optional<URI> checked(String raw) {
        if (raw == null || raw.isBlank() || raw.indexOf('\\') >= 0) {
            return Optional.empty();
        }
        Optional<URI> valid;
        try {
            valid = linkPolicy.validate(raw);
        } catch (RuntimeException e) {
            return Optional.empty();
        }
        if (valid.isEmpty()) {
            return Optional.empty();
        }
        URI uri = valid.get();
        String host = uri.getHost();
        if (!"https".equals(uri.getScheme()) || uri.getPort() != -1 || uri.getUserInfo() != null || host == null
                || !host.equalsIgnoreCase(uri.getRawAuthority()) || !bookHosts.contains(host.toLowerCase(Locale.ROOT))) {
            return Optional.empty();
        }
        return Optional.of(uri);
    }

    private ModelAndView planWithNotice(OwnedJob job, String notice) {
        Optional<PlanResult> loaded = loader.load(job);
        if (loaded.isEmpty()) {
            return new ModelAndView("redirect:/plans/" + job.jobId() + "/status");
        }
        ModelAndView mav = new ModelAndView("plan");
        mav.addAllObjects(support.variables(loaded.get(), job.refToName(), job.jobId()));
        mav.addObject("pdf", false);
        mav.addObject("printView", false);
        mav.addObject("fareNotice", notice);
        return mav;
    }

    private static ModelAndView tooMany() {
        ModelAndView mav = new ModelAndView("error");
        mav.setStatus(HttpStatus.TOO_MANY_REQUESTS);
        mav.addObject("status", 429);
        mav.addObject("title", "Too many requests");
        mav.addObject("message", "Please wait a little and try again.");
        mav.addObject("correlationId", null);
        return mav;
    }
}
