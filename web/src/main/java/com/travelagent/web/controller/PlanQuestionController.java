package com.travelagent.web.controller;

import com.travelagent.web.client.AgentServiceClient;
import com.travelagent.web.client.AgentServiceException;
import com.travelagent.web.contract.PlanAnswer;
import com.travelagent.web.contract.PlanStatus;
import com.travelagent.web.reference.ReferenceData;
import com.travelagent.web.session.JobOwnershipRegistry.OwnedJob;
import jakarta.servlet.http.HttpSession;
import java.time.LocalDate;
import java.time.format.DateTimeFormatter;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.UUID;
import java.util.regex.Pattern;
import org.springframework.context.MessageSource;
import org.springframework.stereotype.Controller;
import org.springframework.ui.Model;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.servlet.mvc.support.RedirectAttributes;

/**
 * The one question of an AWAITING_INPUT job (contract 1.10). All text comes from the message bundle; the agent sends
 * only codes, choice ids and ISO2 codes. The POST is protected by CSRF (Spring Security) and checked against the
 * choices of a fresh status call before anything is sent to the agent.
 */
@Controller
public class PlanQuestionController {

    private static final Set<String> CODES =
            Set.of("PASSPORT_CHOICE", "RESIDENCE_STATUS", "DATES_START", "DATES_FLIGHT", "BUDGET_SCOPE", "DIET_OTHER");
    private static final Pattern CHOICE_ID = Pattern.compile("^[A-Za-z0-9_]{1,24}$");
    private static final int ANSWER_MINUTES = 10;

    private static final Pattern CARRIER = Pattern.compile("^[A-Z0-9]{2}$");
    private static final DateTimeFormatter DATE_FMT =
            DateTimeFormatter.ofPattern("d MMM yyyy", Locale.ENGLISH);

    public record ChoiceView(String id, String label, List<String> details) {
    }

    private final AgentServiceClient client;
    private final PlanAccess access;
    private final MessageSource messages;
    private final ReferenceData reference;

    public PlanQuestionController(AgentServiceClient client, PlanAccess access, MessageSource messages,
                                  ReferenceData reference) {
        this.client = client;
        this.access = access;
        this.messages = messages;
        this.reference = reference;
    }

    private String msg(String key, String fallback, Object... args) {
        return messages.getMessage(key, args, fallback, Locale.ENGLISH);
    }

    @GetMapping("/plans/{id}/question")
    public String show(@PathVariable String id, HttpSession session, Model model) {
        OwnedJob job = access.require(id, session);
        PlanStatus status;
        try {
            status = client.status(job.jobId());
        } catch (AgentServiceException e) {
            return "redirect:/plans/" + job.jobId() + "/status";
        }
        PlanStatus.Question q = status.question();
        if (!status.awaitingInput() || q == null || !CODES.contains(q.code()) || q.choices() == null) {
            return "redirect:/plans/" + job.jobId() + "/status";
        }
        String code = q.code();
        String who = "Traveller";
        if (q.travelerRef() != null) {
            who = job.refToName() == null ? null : job.refToName().get(q.travelerRef());
            if (who == null || who.isBlank()) {
                who = "Traveller " + q.travelerRef().replaceAll("[^0-9]", "");
            }
        }
        String title = switch (code) {
            case "PASSPORT_CHOICE" -> msg("question.PASSPORT_CHOICE.title", "Which passport?", who);
            case "RESIDENCE_STATUS" -> msg("question.RESIDENCE_STATUS.title", "Which residence document?",
                    "your country of residence");
            default -> msg("question." + code + ".title", "One quick question");
        };
        List<ChoiceView> views = new ArrayList<>();
        for (PlanStatus.Choice c : q.choices()) {
            if (c.id() == null || !CHOICE_ID.matcher(c.id()).matches()) {
                return "redirect:/plans/" + job.jobId() + "/status";
            }
            String label;
            List<String> details = List.of();
            if ("DATES_FLIGHT".equals(code)) {
                String from = formatDate(c.startDate());
                String to = formatDate(c.endDate());
                if (from == null || to == null) {
                    return "redirect:/plans/" + job.jobId() + "/status";
                }
                label = msg("question.DATES_FLIGHT.choice.dates", from + " to " + to, from, to);
                details = dateDetails(c);
            } else if ("PASSPORT_CHOICE".equals(code) && c.id().startsWith("nat_")) {
                String country = reference.countries().stream()
                        .filter(o -> o.value().equals(c.country())).map(ReferenceData.Option::label)
                        .findFirst().orElse("Other");
                label = msg("question.PASSPORT_CHOICE.choice.nat", "{0} passport", country);
            } else {
                label = msg("question." + code + ".choice." + c.id(), c.id());
            }
            views.add(new ChoiceView(c.id(), label, details));
        }
        model.addAttribute("jobId", job.jobId().toString());
        model.addAttribute("questionId", q.questionId());
        model.addAttribute("questionTitle", title);
        String help = null;
        if ("PASSPORT_CHOICE".equals(code)) {
            help = msg("question.PASSPORT_CHOICE.help", null);
        } else if ("DATES_FLIGHT".equals(code)) {
            help = msg("question.DATES_FLIGHT.help", null,
                    String.valueOf(q.datesChecked() == null ? 0 : q.datesChecked()),
                    String.valueOf(q.datesPriced() == null ? 0 : q.datesPriced()));
        }
        model.addAttribute("help", help);
        model.addAttribute("choices", views);
        model.addAttribute("defaultChoice", q.defaultChoice());
        model.addAttribute("footer", msg("question.footer", "", ANSWER_MINUTES));
        return "question";
    }

    private static String formatDate(String iso) {
        if (iso == null) {
            return null;
        }
        try {
            return LocalDate.parse(iso).format(DATE_FMT);
        } catch (DateTimeParseException e) {
            return null;
        }
    }

    private List<String> dateDetails(PlanStatus.Choice c) {
        List<String> out = new ArrayList<>();
        if (c.price() != null && c.price().amount() != null && c.price().currency() != null
                && c.price().currency().matches("^[A-Z]{3}$")) {
            out.add(msg("question.DATES_FLIGHT.price", "about {0} per person, price seen on the web, unverified",
                    c.price().amount().toPlainString() + " " + c.price().currency()));
        }
        if (c.stops() == null || c.stops() < 0) {
            out.add(msg("question.DATES_FLIGHT.stops.unknown", "stops not stated"));
        } else {
            out.add(msg("question.DATES_FLIGHT.stops.n", "Stops: {0}", String.valueOf(c.stops())));
        }
        if (c.carriers() != null) {
            List<String> ok = c.carriers().stream().filter(x -> x != null && CARRIER.matcher(x).matches()).toList();
            if (!ok.isEmpty()) {
                out.add(msg("question.DATES_FLIGHT.carriers", "Airlines: {0}", String.join(", ", ok)));
            }
        }
        if (c.tags() != null) {
            for (String t : c.tags()) {
                if (t != null && t.matches("^[A-Z_]{1,24}$")) {
                    String text = msg("question.DATES_FLIGHT.tag." + t, null);
                    if (text != null) {
                        out.add(text);
                    }
                }
            }
        }
        return out;
    }

    @PostMapping("/plans/{id}/question")
    public String answer(@PathVariable String id, @RequestParam String questionId, @RequestParam String choiceId,
                         HttpSession session, RedirectAttributes flash) {
        OwnedJob job = access.require(id, session);
        String back = "redirect:/plans/" + job.jobId() + "/status";
        UUID qid;
        try {
            qid = UUID.fromString(questionId);
        } catch (IllegalArgumentException e) {
            flash.addFlashAttribute("questionClosed", true);
            return back;
        }
        if (!CHOICE_ID.matcher(choiceId).matches()) {
            flash.addFlashAttribute("questionClosed", true);
            return back;
        }
        try {
            PlanStatus fresh = client.status(job.jobId());
            PlanStatus.Question q = fresh.question();
            boolean offered = fresh.awaitingInput() && q != null && q.choices() != null
                    && qid.toString().equals(q.questionId())
                    && q.choices().stream().anyMatch(c -> choiceId.equals(c.id()));
            if (!offered) {
                flash.addFlashAttribute("questionClosed", true);
                return back;
            }
            client.answer(job.jobId(), new PlanAnswer(qid.toString(), choiceId));
        } catch (AgentServiceException.Conflict | AgentServiceException.NotFound e) {
            flash.addFlashAttribute("questionClosed", true);
        } catch (AgentServiceException e) {
            flash.addFlashAttribute("questionClosed", true);
        }
        return back;
    }
}
