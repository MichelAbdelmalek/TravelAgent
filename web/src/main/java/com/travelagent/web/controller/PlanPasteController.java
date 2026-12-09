package com.travelagent.web.controller;

import com.travelagent.web.client.AgentServiceClient;
import com.travelagent.web.client.AgentServiceException;
import com.travelagent.web.contract.PasteEntryRequest;
import com.travelagent.web.contract.PasteEntryResult;
import com.travelagent.web.contract.PasteVisaRequest;
import com.travelagent.web.contract.PasteVisaResult;
import com.travelagent.web.contract.PlanResult;
import com.travelagent.web.session.JobOwnershipRegistry;
import com.travelagent.web.session.JobOwnershipRegistry.OwnedJob;
import com.travelagent.web.view.Fmt;
import com.travelagent.web.view.PlanViewSupport;
import jakarta.servlet.http.HttpSession;
import java.util.Locale;
import java.util.Optional;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Controller;
import org.springframework.ui.Model;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.server.ResponseStatusException;

/**
 * "Paste what the page says" on the visa tab (contract 1.13). Stateless: the text goes to the agent, the answer is
 * rendered into this one response, and nothing is stored or logged here. The visa pair comes from the loaded plan, not
 * from the form; the 20,000 character cap is enforced before any call. CSRF is enforced by Spring Security.
 */
@Controller
public class PlanPasteController {

    private final PlanAccess access;
    private final PlanLoader loader;
    private final PlanViewSupport support;
    private final AgentServiceClient client;
    private final JobOwnershipRegistry registry;

    public PlanPasteController(PlanAccess access, PlanLoader loader, PlanViewSupport support, AgentServiceClient client,
                               JobOwnershipRegistry registry) {
        this.access = access;
        this.loader = loader;
        this.support = support;
        this.client = client;
        this.registry = registry;
    }

    @PostMapping("/plans/{id}/paste/visa")
    public String pasteVisa(@PathVariable String id, @RequestParam String residence, @RequestParam String destination,
                            @RequestParam String sourceUrl, @RequestParam("text") String rawText, HttpSession session, Model model) {
        String text = rawText.replace("\r\n", "\n").replace('\r', '\n'); // a browser counts a break as 1 character but submits 2
        OwnedJob job = access.require(id, session);
        Optional<PlanResult> loaded = loader.load(job);
        if (loaded.isEmpty()) {
            return "redirect:/plans/" + job.jobId() + "/status";
        }
        PlanResult plan = loaded.get();
        PlanResult.VisaSection visa = plan.visa();
        if (visa == null || !same(residence, visa.residenceCountry()) || !same(destination, visa.destinationCountry())) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST);
        }
        if (text.isBlank() || text.length() > PasteVisaRequest.MAX_TEXT || sourceUrl.isBlank()
                || sourceUrl.length() > PasteVisaRequest.MAX_URL) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST);
        }
        PasteVisaResult result;
        try {
            result = client.pasteVisa(new PasteVisaRequest(
                    visa.residenceCountry().toUpperCase(Locale.ROOT), visa.destinationCountry().toUpperCase(Locale.ROOT),
                    sourceUrl.strip(), text));
        } catch (AgentServiceException.Validation e) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST);
        }
        model.addAllAttributes(support.variables(plan, job.refToName(), job.jobId()));
        model.addAttribute("pdf", false);
        model.addAttribute("printView", false);
        model.addAttribute("pasteResult", result);
        return "plan";
    }

    /**
     * "Paste what the page says about who needs a visa" (contract 1.14). The text goes to the agent for this plan only;
     * nothing is stored or logged here. The passport must be one the party holds. After the call the cached result is
     * dropped and the plan is loaded again, so the page shows the answer the agent now holds.
     */
    @PostMapping("/plans/{id}/paste/entry")
    public String pasteEntry(@PathVariable String id, @RequestParam String nationality, @RequestParam String sourceUrl,
                             @RequestParam("text") String rawText, HttpSession session, Model model) {
        String text = rawText.replace("\r\n", "\n").replace('\r', '\n');
        OwnedJob job = access.require(id, session);
        Optional<PlanResult> loaded = loader.load(job);
        if (loaded.isEmpty()) {
            return "redirect:/plans/" + job.jobId() + "/status";
        }
        String nat = nationality == null ? "" : nationality.strip().toUpperCase(Locale.ROOT);
        if (loaded.get().visa() == null || !Fmt.partyNationalities(loaded.get().visa()).contains(nat)) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST);
        }
        if (text.isBlank() || text.length() > PasteVisaRequest.MAX_TEXT || sourceUrl.isBlank()
                || sourceUrl.length() > PasteVisaRequest.MAX_URL) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST);
        }
        PasteEntryResult result;
        try {
            result = client.pasteEntry(job.jobId(), new PasteEntryRequest(nat, sourceUrl.strip(), text));
        } catch (AgentServiceException.Validation e) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST);
        } catch (AgentServiceException.Conflict e) {
            return "redirect:/plans/" + job.jobId() + "/status";
        } catch (AgentServiceException.NotFound e) {
            registry.remove(job.jobId());
            throw new ResourceNotFoundException();
        }
        registry.evictResult(job.jobId());
        PlanResult plan;
        try {
            plan = loader.load(job).orElse(loaded.get());
        } catch (AgentServiceException e) {
            plan = loaded.get(); // the paste was applied; if the reload fails, show the banner on the plan as it was loaded
        }
        model.addAllAttributes(support.variables(plan, job.refToName(), job.jobId()));
        model.addAttribute("pdf", false);
        model.addAttribute("printView", false);
        model.addAttribute("pasteEntryResult", result);
        model.addAttribute("pasteEntryNationality", nat);
        return "plan";
    }

    private static boolean same(String a, String b) {
        return a != null && b != null && a.strip().equalsIgnoreCase(b.strip());
    }
}
