package com.travelagent.web.controller;

import com.travelagent.web.client.AgentServiceClient;
import com.travelagent.web.client.AgentServiceException;
import com.travelagent.web.contract.PlanResult;
import com.travelagent.web.session.JobOwnershipRegistry;
import com.travelagent.web.session.JobOwnershipRegistry.OwnedJob;
import com.travelagent.web.view.PlanViewSupport;
import jakarta.servlet.http.HttpSession;
import java.util.Optional;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Controller;
import org.springframework.ui.Model;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.servlet.mvc.support.RedirectAttributes;

@Controller
public class PlanViewController {

    private static final Logger log = LoggerFactory.getLogger(PlanViewController.class);

    private final PlanAccess access;
    private final PlanLoader loader;
    private final PlanViewSupport support;
    private final AgentServiceClient client;
    private final JobOwnershipRegistry registry;

    public PlanViewController(PlanAccess access, PlanLoader loader, PlanViewSupport support,
                              AgentServiceClient client, JobOwnershipRegistry registry) {
        this.access = access;
        this.loader = loader;
        this.support = support;
        this.client = client;
        this.registry = registry;
    }

    @GetMapping("/plans/{id}")
    public String view(@PathVariable String id, HttpSession session, Model model) {
        return render(id, session, model, "plan", false);
    }

    @GetMapping("/plans/{id}/print")
    public String print(@PathVariable String id, HttpSession session, Model model) {
        return render(id, session, model, "plan-print", false);
    }

    private String render(String id, HttpSession session, Model model, String view, boolean pdf) {
        OwnedJob job = access.require(id, session);
        Optional<PlanResult> result = loader.load(job);
        if (result.isEmpty()) {
            return "redirect:/plans/" + job.jobId() + "/status";
        }
        model.addAllAttributes(support.variables(result.get(), job.refToName(), job.jobId()));
        model.addAttribute("pdf", pdf);
        model.addAttribute("printView", "plan-print".equals(view));
        return view;
    }

    @PostMapping("/plans/{id}/delete")
    public String delete(@PathVariable String id, HttpSession session, RedirectAttributes flash) {
        OwnedJob job = access.require(id, session);
        try {
            client.delete(job.jobId());
            flash.addFlashAttribute("deleted", Boolean.TRUE);
        } catch (AgentServiceException e) {
            log.warn("delete upstream failed: {}", e.getClass().getSimpleName());
            flash.addFlashAttribute("deleteFailed", Boolean.TRUE);
        }
        registry.remove(job.jobId());
        return "redirect:/";
    }
}
