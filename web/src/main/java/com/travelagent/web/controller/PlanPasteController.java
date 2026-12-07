package com.travelagent.web.controller;

import com.travelagent.web.client.AgentServiceClient;
import com.travelagent.web.client.AgentServiceException;
import com.travelagent.web.contract.PasteVisaRequest;
import com.travelagent.web.contract.PasteVisaResult;
import com.travelagent.web.contract.PlanResult;
import com.travelagent.web.session.JobOwnershipRegistry.OwnedJob;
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

    public PlanPasteController(PlanAccess access, PlanLoader loader, PlanViewSupport support, AgentServiceClient client) {
        this.access = access;
        this.loader = loader;
        this.support = support;
        this.client = client;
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

    private static boolean same(String a, String b) {
        return a != null && b != null && a.strip().equalsIgnoreCase(b.strip());
    }
}
