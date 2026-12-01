package com.travelagent.web.controller;

import com.travelagent.web.client.AgentServiceClient;
import com.travelagent.web.client.AgentServiceException;
import com.travelagent.web.contract.PlanAccepted;
import com.travelagent.web.form.TripForm;
import com.travelagent.web.mapping.TripFormMapper;
import com.travelagent.web.session.JobOwnershipRegistry;
import jakarta.servlet.http.HttpServletResponse;
import jakarta.servlet.http.HttpSession;
import jakarta.validation.Valid;
import java.time.Clock;
import java.time.LocalDate;
import java.util.UUID;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.propertyeditors.StringTrimmerEditor;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Controller;
import org.springframework.ui.Model;
import org.springframework.validation.BindingResult;
import org.springframework.validation.FieldError;
import org.springframework.web.bind.WebDataBinder;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.InitBinder;
import org.springframework.web.bind.annotation.ModelAttribute;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.servlet.ModelAndView;

/**
 * The trip wizard. A single form is posted to POST /plan. A server-side fallback (POST /plan/new) adds and
 * removes travelers and prior visas for browsers without JavaScript.
 */
@Controller
public class PlanWizardController {

    private static final Logger log = LoggerFactory.getLogger(PlanWizardController.class);
    static final int MAX_PRIOR_VISAS = 5;

    private final AgentServiceClient client;
    private final JobOwnershipRegistry registry;
    private final TripFormMapper mapper;
    private final Clock clock;

    public PlanWizardController(AgentServiceClient client, JobOwnershipRegistry registry, TripFormMapper mapper,
                                Clock clock) {
        this.client = client;
        this.registry = registry;
        this.mapper = mapper;
        this.clock = clock;
    }

    @InitBinder("tripForm")
    void initBinder(WebDataBinder binder) {
        binder.setAutoGrowCollectionLimit(20); // must be first: DataBinder rejects it once configured
        binder.registerCustomEditor(String.class, new StringTrimmerEditor(true));
    }

    @GetMapping("/plan/new")
    public String newPlan(Model model) {
        model.addAttribute("tripForm", TripForm.empty());
        addCommon(model, 1);
        return "wizard";
    }

    /** Non-JS fallback: add/remove travelers and prior visas, then re-render the form. */
    @PostMapping("/plan/new")
    public String edit(@ModelAttribute("tripForm") TripForm form,
                       BindingResult bindingResult,
                       @RequestParam(required = false) String addTraveler,
                       @RequestParam(required = false) Integer removeTraveler,
                       @RequestParam(required = false) Integer addVisa,
                       @RequestParam(required = false) String removeVisa,
                       Model model) {
        var travelers = form.getTravelers();
        if (addTraveler != null && travelers.size() < TripForm.MAX_TRAVELERS) {
            travelers.add(new TripForm.TravelerForm());
        }
        if (removeTraveler != null && travelers.size() > 1 && removeTraveler >= 0 && removeTraveler < travelers.size()) {
            travelers.remove(removeTraveler.intValue());
        }
        if (addVisa != null && addVisa >= 0 && addVisa < travelers.size()) {
            var visas = travelers.get(addVisa).getPriorVisas();
            if (visas.size() < MAX_PRIOR_VISAS) {
                visas.add(new TripForm.PriorVisaForm());
            }
        }
        if (removeVisa != null && removeVisa.matches("\\d{1,2}:\\d{1,2}")) {
            String[] parts = removeVisa.split(":");
            int ti = Integer.parseInt(parts[0]);
            int vi = Integer.parseInt(parts[1]);
            if (ti < travelers.size() && vi < travelers.get(ti).getPriorVisas().size()) {
                travelers.get(ti).getPriorVisas().remove(vi);
            }
        }
        model.addAttribute("tripForm", form);
        addCommon(model, 1);
        return "wizard";
    }

    @PostMapping("/plan")
    public ModelAndView submit(@Valid @ModelAttribute("tripForm") TripForm form,
                               BindingResult bindingResult,
                               HttpSession session,
                               HttpServletResponse response,
                               Model model) {
        if (bindingResult.hasErrors()) {
            addCommon(model, firstErrorStep(bindingResult));
            return new ModelAndView("wizard", model.asMap());
        }
        TripFormMapper.MappedRequest mapped = mapper.map(form, LocalDate.now(clock));
        try {
            PlanAccepted accepted = client.submit(mapped.request());
            UUID jobId = UUID.fromString(accepted.jobId());
            registry.register(JobOwnershipRegistry.ownerToken(session), jobId, mapped.refToName());
            ModelAndView redirect = new ModelAndView("redirect:/plans/" + jobId + "/status");
            redirect.setStatus(HttpStatus.SEE_OTHER);
            return redirect;
        } catch (AgentServiceException.Validation e) {
            bindingResult.reject("agent.validation",
                    "The planning service could not accept some of your details. Please review the form.");
            e.details().stream().limit(5).forEach(d -> bindingResult.reject("agent.validation.detail",
                    "Please check: " + sanitizeDetail(d.field())));
            log.info("agent rejected request: {} detail(s)", e.details().size());
        } catch (AgentServiceException.Unavailable e) {
            response.setStatus(HttpStatus.SERVICE_UNAVAILABLE.value());
            bindingResult.reject("agent.unavailable",
                    "The planning service is busy right now. Your answers are kept below. Please try again in a few minutes.");
        } catch (AgentServiceException | IllegalArgumentException e) {
            log.warn("submit failed: {}", e.getClass().getSimpleName());
            response.setStatus(HttpStatus.BAD_GATEWAY.value());
            bindingResult.reject("agent.error",
                    "Something went wrong while contacting the planning service. Please try again.");
        }
        addCommon(model, 6);
        return new ModelAndView("wizard", model.asMap());
    }

    private void addCommon(Model model, int startStep) {
        model.addAttribute("capabilities", client.capabilities());
        model.addAttribute("startStep", startStep);
    }

    /** Field names from the agent are server-chosen, but are still reduced to a safe character set. */
    private static String sanitizeDetail(String field) {
        if (field == null) {
            return "your details";
        }
        String s = field.replaceAll("[^A-Za-z0-9_.\\[\\]]", "");
        return s.isEmpty() ? "your details" : s;
    }

    /** Maps the first failing field to the wizard step that contains it. */
    static int firstErrorStep(BindingResult br) {
        int min = br.hasGlobalErrors() ? 6 : Integer.MAX_VALUE;
        for (FieldError fe : br.getFieldErrors()) {
            min = Math.min(min, stepOf(fe.getField()));
        }
        return min == Integer.MAX_VALUE ? 1 : min;
    }

    static int stepOf(String field) {
        if (field.startsWith("travelers")) {
            return 1;
        }
        if (field.startsWith("residence") || field.startsWith("permit") || field.startsWith("origin")
                || field.startsWith("destination") || field.startsWith("tripPurpose")) {
            return 2;
        }
        if (field.startsWith("dates")) {
            return 3;
        }
        if (field.startsWith("budget")) {
            return 4;
        }
        if (field.startsWith("diet") || field.startsWith("preferences")) {
            return 5;
        }
        return 6;
    }
}
