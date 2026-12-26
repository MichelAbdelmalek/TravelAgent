package com.travelagent.web.export;

import com.travelagent.web.contract.Link;
import com.travelagent.web.contract.Money;
import com.travelagent.web.contract.PlanResult;
import com.travelagent.web.contract.PlanResult.BudgetLine;
import com.travelagent.web.contract.PlanResult.CityStay;
import com.travelagent.web.contract.PlanResult.HotelRecommendation;
import com.travelagent.web.contract.PlanResult.ItineraryDay;
import com.travelagent.web.contract.PlanResult.ItineraryItem;
import com.travelagent.web.contract.PlanResult.Restaurant;
import com.travelagent.web.contract.PlanResult.TimelineItem;
import com.travelagent.web.contract.PlanResult.TravelerVisa;
import com.travelagent.web.contract.PlanResult.VisaFee;
import com.travelagent.web.security.LinkPolicy;
import com.travelagent.web.view.AiLabels;
import com.travelagent.web.view.DiningView;
import com.travelagent.web.view.ItineraryView;
import com.travelagent.web.view.FlightView;
import com.travelagent.web.view.Fmt;
import com.travelagent.web.view.GooglePlaceView;
import com.travelagent.web.view.LinkHelper;
import com.travelagent.web.view.LinkView;
import com.travelagent.web.view.VisaView;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import org.springframework.stereotype.Component;

/**
 * Deterministic Markdown export. All model-written text is escaped, and links are emitted only after
 * {@link LinkPolicy} validation (visa links on non-official domains are marked).
 */
@Component
public class MarkdownExporter {

    static final String DEFAULT_DISCLAIMER = "This plan is informational only and is not legal or immigration "
            + "advice. Visa rules, fees, prices and availability change frequently; always verify on the official "
            + "sites linked. Prices are indicative.";

    private final LinkPolicy policy;
    private final Fmt fmt = new Fmt();
    private final AiLabels ai = new AiLabels();

    public MarkdownExporter(LinkPolicy policy) {
        this.policy = policy;
    }

    public String export(PlanResult r, Map<String, String> names) {
        StringBuilder sb = new StringBuilder(8192);
        String disclaimer = r.disclaimer() == null || r.disclaimer().isBlank() ? DEFAULT_DISCLAIMER : r.disclaimer();
        String title = r.overview() != null && r.overview().title() != null ? r.overview().title() : "Travel plan";

        sb.append("# ").append(esc(title)).append("\n\n");
        sb.append("> **Disclaimer:** ").append(esc(disclaimer)).append("\n\n");
        if (names != null && !names.isEmpty()) {
            sb.append("**Travelers:** ").append(esc(String.join(", ", new java.util.TreeMap<>(names).values())))
                    .append("\n\n");
        }
        if (r.generatedAt() != null) {
            sb.append("_Generated: ").append(esc(r.generatedAt())).append("_\n\n");
        }
        overview(sb, r, names);
        visa(sb, r, names);
        flights(sb, r);
        hotels(sb, r);
        itinerary(sb, r);
        placesToVisit(sb, r);
        food(sb, r);
        budget(sb, r);
        checklist(sb, r);
        essentials(sb, r);

        sb.append("\n---\n\n> ").append(esc(disclaimer)).append("\n");
        return sb.toString();
    }

    // ------------------------------------------------------------------ sections

    private void overview(StringBuilder sb, PlanResult r, Map<String, String> names) {
        var o = r.overview();
        if (o == null) {
            return;
        }
        sb.append("## Overview\n\n");
        line(sb, o.summary());
        if (o.resolvedDates() != null) {
            var d = o.resolvedDates();
            sb.append("**Dates:** ").append(esc(fmt.date(d.startDate()))).append(" to ")
                    .append(esc(fmt.date(d.endDate())));
            if (d.nights() != null) {
                sb.append(" (").append(d.nights()).append(" nights)");
            }
            sb.append("\n\n");
            line(sb, d.rationale());
        }
        if (notEmpty(o.cityPlan())) {
            sb.append("| City | Check-in | Check-out | Nights |\n|---|---|---|---|\n");
            for (var c : o.cityPlan()) {
                sb.append("| ").append(cell(c.city())).append(" | ").append(cell(fmt.date(c.checkIn())))
                        .append(" | ").append(cell(fmt.date(c.checkOut()))).append(" | ")
                        .append(c.nights() == null ? "" : c.nights()).append(" |\n");
            }
            sb.append("\n");
        }
        bullets(sb, "Highlights", o.highlights());
        if (notEmpty(o.warnings())) {
            sb.append("### Warnings\n\n");
            var groups = com.travelagent.web.view.PlanViewSupport.warningGroups(r);
            for (var g : groups) {
                if (groups.size() > 1) {
                    sb.append("**").append(esc(g.title())).append("**\n\n");
                }
                for (var w : g.warnings()) {
                    sb.append("- **").append(esc(fmt.label(w.severity()))).append(":** ").append(esc(w.message()));
                    if (notEmpty(w.travelerRefs())) {
                        sb.append(" (").append(esc(fmt.whoList(names, w.travelerRefs()))).append(")");
                    }
                    sb.append("\n");
                }
                sb.append("\n");
            }
        }
    }

    private void visa(StringBuilder sb, PlanResult r, Map<String, String> names) {
        var v = r.visa();
        if (v == null) {
            return;
        }
        sb.append("## Visa and entry requirements\n\n");
        sb.append("> **Not legal or immigration advice.** Verify on the official sites. Apply only through official "
                + "portals or authorized providers; never pay unofficial sites.\n\n");
        line(sb, v.summary());
        var checkLines = fmt.researchLines(v.entryResearch());
        for (var cl : checkLines) {
            sb.append("_").append(esc(cl.text())).append("_");
            if (cl.startLink() != null) {
                sb.append(" Start here:");
                linkInline(sb, cl.startLink(), true);
            }
            sb.append("\n\n");
        }
        if (notEmpty(v.entryResearch())) {
            sb.append("### Entry check\n\n| Passport | Result | Reason | Checked | Source |\n|---|---|---|---|---|\n");
            for (var row : v.entryResearch()) {
                if (row == null) {
                    continue;
                }
                String reason = row.reason() == null ? "" : fmt.label(row.reason());
                String src = "";
                if (row.source() != null && row.source().url() != null) {
                    Link sl = new Link(row.source().url(), row.source().title(), "INFO", row.source().domain(),
                            row.source().trust(), true, null);
                    src = policy.toView(sl, true).map(this::render).orElse("");
                }
                sb.append("| ").append(cell(row.nationality())).append(" | ").append(cell(fmt.label(row.outcome())))
                        .append(" | ").append(cell(reason)).append(" | ")
                        .append(cell(row.checkedOn() == null ? "" : fmt.date(row.checkedOn()))).append(" | ")
                        .append(cell(src)).append(" |\n");
            }
            sb.append("\n");
        }
        VisaView vv = VisaView.of(r, names, null, new LinkHelper(policy), fmt);
        entryAtAGlance(sb, vv);
        if (notEmpty(v.perTraveler())) {
            sb.append("| Traveler | Requirement | Visa type | Max stay | Confidence |\n|---|---|---|---|---|\n");
            for (TravelerVisa t : v.perTraveler()) {
                sb.append("| ").append(cell(fmt.who(names, t.travelerRef()))).append(" | ")
                        .append(cell(fmt.requirementLabel(t.requirement()))).append(" | ").append(cell(t.visaType()))
                        .append(" | ").append(cell(t.maxStay())).append(" | ")
                        .append(cell(fmt.label(t.confidence()))).append(" |\n");
            }
            sb.append("\n");
        }
        var app = v.application();
        if (app != null) {
            sb.append("### Where and how to apply\n\n");
            if ("UNKNOWN".equals(app.channel())) {
                sb.append("- ").append(esc(vv.channelUnknownLead()));
                if (vv.portal() != null) {
                    sb.append(" The official portal names it: ").append(render(vv.portal())).append(".");
                }
                sb.append("\n");
            } else if (app.channel() != null) {
                sb.append(Boolean.FALSE.equals(app.channelConfirmed())
                        ? "- **Likely channel (not confirmed):** " : "- **Channel:** ").append(esc(fmt.label(app.channel())));
                if (app.providerName() != null) {
                    sb.append(" (").append(esc(app.providerName())).append(")");
                }
                sb.append("\n");
            }
            if (app.jurisdictionNote() != null) {
                sb.append("- ").append(esc(app.jurisdictionNote())).append("\n");
            }
            linkBullet(sb, "Official information", app.officialInfoLink(), true);
            linkBullet(sb, "Application form", app.applicationFormLink(), true);
            linkBullet(sb, "Appointment", app.appointmentLink(), true);
            String who = fmt.appliesTo(v.perTraveler(), names);
            if (who != null) {
                sb.append("- Applies to: ").append(esc(who)).append("\n");
            }
            if (notEmpty(app.facts())) {
                sb.append("\n**Details** (official page or reviewed list, verify):\n\n");
                for (var f : app.facts()) {
                    sb.append("- ").append(esc(fmt.factLabel(f.kind()))).append(": ").append(esc(f.text()));
                    linkInline(sb, f.link(), true);
                    sb.append(" (").append(f.checkedOn() == null ? "" : esc(fmt.date(f.checkedOn()))).append(")\n");
                }
            }
            String notStated = fmt.notStatedLine(app.unknownFacts());
            if (notStated != null) {
                sb.append("- ").append(esc(notStated)).append("\n");
            }
            if (notEmpty(app.centers())) {
                for (var c : app.centers()) {
                    sb.append("- Center: ").append(esc(c.city())).append(c.address() == null ? "" : ", " + esc(c.address()));
                    linkInline(sb, c.link(), true);
                    sb.append("\n");
                }
            }
            sb.append("\n");
        }
        if (notEmpty(v.steps())) {
            sb.append("### Steps\n\n");
            int n = 1;
            for (var s : v.steps()) {
                sb.append(s.order() != null ? s.order() : n).append(". **").append(esc(s.title())).append("**");
                if (s.detail() != null) {
                    sb.append(" - ").append(esc(s.detail()));
                }
                linkInline(sb, s.link(), true);
                sb.append("\n");
                n++;
            }
            sb.append("\n");
        }
        if (v.processingTime() != null) {
            var p = v.processingTime();
            sb.append("**Typical processing time:** ").append(p.typicalDaysMin() == null ? "?" : p.typicalDaysMin())
                    .append(" to ").append(p.typicalDaysMax() == null ? "?" : p.typicalDaysMax()).append(" days. ")
                    .append(esc(p.note())).append("\n\n");
        }
        if (notEmpty(v.fees())) {
            sb.append("### Fees\n\n| Fee | Amount | Per | Note |\n|---|---|---|---|\n");
            for (VisaFee f : v.fees()) {
                sb.append("| ").append(cell(f.label())).append(" | ").append(cell(fmt.money(f.fee()))).append(" | ")
                        .append(cell(fmt.label(f.per()))).append(" | ").append(cell(f.note())).append(" |\n");
            }
            sb.append("\n");
        }
        visaTimeline(sb, vv);
        visaChecklists(sb, vv);
        visaFunds(sb, vv);
        visaTips(sb, vv);
        visaLive(sb, vv);
        sources(sb, "Sources", v.sources(), true);
        if (vv.datasetUsed()) {
            sb.append("_").append(esc(VisaView.DATASET_ATTRIBUTION)).append("_\n\n");
        }
        if (v.disclaimer() != null) {
            sb.append("_").append(esc(v.disclaimer())).append("_\n\n");
        }
    }

    private void entryAtAGlance(StringBuilder sb, VisaView vv) {
        if (vv.entry().isEmpty()) {
            return;
        }
        sb.append("### Entry at a glance\n\n");
        for (VisaView.EntryRow e : vv.entry()) {
            sb.append("- **").append(esc(e.name())).append(":** ").append(esc(e.label()));
            if (!e.limit().isEmpty()) {
                sb.append(", ").append(esc(e.limit()));
            }
            if ("NONE".equals(e.originKind())) {
                sb.append(" - ").append(esc(e.unknownLead())).append(" ");
                if (e.portal() != null) {
                    sb.append("Check it here: ").append(render(e.portal())).append(", or ask ")
                            .append(esc(e.unknownEmbassy())).append(".");
                } else {
                    sb.append("Ask ").append(esc(e.unknownEmbassy())).append(".");
                }
            } else {
                sb.append(" - ").append(esc(e.originText()));
            }
            if (("OFFICIAL".equals(e.originKind()) || e.originKind().startsWith("RESEARCHED_"))
                    && e.officialSource() != null) {
                sb.append(": ").append(render(e.officialSource()));
            }
            if (!e.dateText().isEmpty()) {
                sb.append(", checked ").append(esc(e.dateText()));
            }
            if (e.stale()) {
                sb.append(" (may be out of date)");
            }
            sb.append("\n");
            for (VisaView.NatRow n : e.nationalities()) {
                sb.append("  - ").append(esc(n.name())).append(": ").append(esc(n.label()));
                if (!n.limit().isEmpty()) {
                    sb.append(", ").append(esc(n.limit()));
                }
                sb.append(n.best() ? " (most favourable)" : "").append("\n");
            }
            if (e.checker() != null) {
                sb.append("  - [").append(esc(VisaView.CHECKER_LABEL)).append("](")
                        .append(e.checker().url().replace("(", "%28").replace(")", "%29"))
                        .append(") **(unofficial site: verify)**");
                if (!e.nationalityText().isEmpty()) {
                    sb.append(" Nationality: ").append(esc(e.nationalityText())).append(".");
                }
                sb.append(" Destination: ").append(esc(e.destination())).append(".\n");
            }
            for (String note : e.notes()) {
                sb.append("  - ").append(esc(note)).append("\n");
            }
        }
        sb.append("\n");
    }

    private void visaTimeline(StringBuilder sb, VisaView vv) {
        if (vv.timeline().isEmpty()) {
            return;
        }
        sb.append("### Visa timeline\n\n");
        for (VisaView.TimelineRow t : vv.timeline()) {
            sb.append("- ").append(esc(t.date())).append(": ").append(esc(t.label()));
            if (t.overdue()) {
                sb.append(" **(overdue)**");
            }
            factMarks(sb, t.fact());
            sb.append("\n");
        }
        sb.append("\n");
    }

    /** Checklist per traveler and group: {@code - [ ] name (status) - source: domain, checked date}. */
    private void visaChecklists(StringBuilder sb, VisaView vv) {
        if (vv.checklists().isEmpty()) {
            return;
        }
        sb.append("### Documents checklist\n\n");
        if (vv.provenance() != null) {
            sb.append("_").append(esc(vv.provenance().text())).append("_\n\n");
        }
        for (VisaView.Checklist c : vv.checklists()) {
            sb.append("#### ").append(esc(c.title())).append("\n\n");
            for (VisaView.DocGroupView g : c.groups()) {
                sb.append("**").append(esc(g.label())).append("**\n\n");
                for (VisaView.DocItem d : g.items()) {
                    sb.append("- [ ] ").append(esc(d.name())).append(" (").append(esc(d.statusKey())).append(")");
                    if (!d.appliesTo().isEmpty()) {
                        sb.append(" [").append(esc(d.appliesTo())).append("]");
                    }
                    sb.append(" - ");
                    factSource(sb, d.fact());
                    if (d.fact() != null && d.fact().stale()) {
                        sb.append(" (may be out of date)");
                    }
                    sb.append("\n");
                    if (d.detail() != null) {
                        sb.append("  - ").append(esc(d.detail())).append("\n");
                    }
                    for (String p : d.prepareTips()) {
                        sb.append("  - Prepare: ").append(esc(p)).append("\n");
                    }
                }
                sb.append("\n");
            }
        }
    }

    private void visaFunds(StringBuilder sb, VisaView vv) {
        var f = vv.funds();
        if (f == null) {
            return;
        }
        sb.append("### Funds check\n\n- Plan budget: ").append(esc(f.budget())).append("; per person per day: ")
                .append(esc(f.perPersonPerDay())).append("; plan estimate: ").append(esc(f.estimate())).append("\n");
        if (f.sourced()) {
            sb.append("- Official reference: ").append(esc(f.reference())).append("\n");
        }
        sb.append("- ").append(esc(f.statusLabel())).append("\n\n");
    }

    private void visaTips(StringBuilder sb, VisaView vv) {
        if (vv.explanation() != null) {
            sb.append("### Make your file complete and consistent\n\n");
            if (!"RULES".equals(vv.explanationOrigin())) {
                sb.append(AiLabels.MD_PREFIX).append(" ").append(esc(vv.explanation())).append("\n\n");
            } else {
                sb.append(esc(vv.explanation())).append("\n\n");
            }
        } else if (!vv.tips().isEmpty()) {
            sb.append("### Make your file complete and consistent\n\n");
        }
        for (VisaView.TipRow t : vv.tips()) {
            sb.append("- **").append(esc(t.title())).append("**");
            if (!t.who().isEmpty()) {
                sb.append(" (").append(esc(t.who())).append(")");
            }
            sb.append(": ").append(esc(t.text()));
            for (LinkView lv : t.links()) {
                sb.append(" ").append(render(lv));
            }
            factMarks(sb, t.fact());
            sb.append("\n");
        }
        if (!vv.tips().isEmpty()) {
            sb.append("\n");
        }
        if (!vv.extraItems().isEmpty()) {
            sb.append("### Also listed on the official page\n\n");
            for (VisaView.ExtraItem i : vv.extraItems()) {
                sb.append("- ").append(esc(i.text())).append("\n");
            }
            sb.append("\n");
        }
    }

    private void visaLive(StringBuilder sb, VisaView vv) {
        if (!vv.officialNotices().isEmpty()) {
            sb.append("### Latest official notices\n\n");
            for (LinkView lv : vv.officialNotices()) {
                sb.append("- ").append(render(lv)).append("\n");
            }
            sb.append("\n");
        }
        if (!vv.live().isEmpty()) {
            sb.append("### Live source check\n\n");
            for (VisaView.LiveRow r : vv.live()) {
                sb.append("- ").append(render(r.link())).append(": ");
                if (!r.checkedLive().isEmpty()) {
                    sb.append(esc(r.checkedLive())).append(", ");
                }
                sb.append(esc(r.statusLabel())).append("\n");
            }
            sb.append("\n");
        }
    }

    private static void factSource(StringBuilder sb, VisaView.FactView f) {
        if (f == null) {
            sb.append("source: not listed");
            return;
        }
        sb.append("source: ").append(f.source() == null ? "not listed" : esc(f.source().domain()));
        if (!f.dateText().isEmpty()) {
            sb.append(", ").append(f.dateText().startsWith("Checked ") ? "checked " + esc(f.dateText().substring(8))
                    : esc(f.dateText().substring(0, 1).toLowerCase() + f.dateText().substring(1)));
        }
        if (!f.originLabel().isEmpty() && (f.unverified() || f.originLabel().startsWith("Found"))) {
            sb.append(" (").append(esc(f.originLabel())).append(")");
        } else if (f.unverified()) {
            sb.append(" (unverified)");
        }
        if (f.draft()) {
            sb.append(" (draft, awaiting review)");
        }
    }

    private static void factMarks(StringBuilder sb, VisaView.FactView f) {
        if (f == null) {
            return;
        }
        if (f.stale()) {
            sb.append(" (may be out of date)");
        }
        if (f.draft()) {
            sb.append(" (draft, awaiting review)");
        }
        if (f.unverified()) {
            sb.append(" (unverified)");
        }
    }

    private static final java.util.ResourceBundle MESSAGES =
            java.util.ResourceBundle.getBundle("messages", java.util.Locale.ENGLISH);

    private static String msg(String key, Object... args) {
        String pattern = MESSAGES.getString(key);
        return args.length == 0 ? pattern : new java.text.MessageFormat(pattern, java.util.Locale.ENGLISH).format(args);
    }

    /** Fare picks (1.17) as text. Never a link and never a Book entry, by plan ruling R12. */
    private void farePicks(StringBuilder sb, FlightView v) {
        sb.append("### ").append(esc(msg("fares.title"))).append("\n\n");
        for (FlightView.FareRow r : v.fareRows()) {
            List<String> labels = r.labelKeys().stream().map(k -> msg(k)).toList();
            sb.append("- **").append(esc(String.join(", ", labels))).append("**: ")
                    .append(esc(msg("fares.per_person", r.price())));
            if (r.priceConverted() != null) {
                sb.append(" (").append(esc(r.priceConverted())).append(")");
            }
            if (r.out() != null) {
                sb.append(", ").append(fareLeg(r.out()));
            }
            if (r.back() != null) {
                sb.append(". Return: ").append(fareLeg(r.back()));
            }
            sb.append(". ");
            if (r.sourceKey() != null) {
                sb.append(esc(msg(r.sourceKey()))).append(". ");
            }
            if (r.bags() != null) {
                sb.append(esc(r.bags())).append(". ");
            }
            String fresh = switch (r.freshnessKey()) {
                case "fares.fresh.hours" -> msg("fares.fresh.hours", r.freshnessHours());
                case "fares.fresh.live" -> msg("fares.fresh.live");
                default -> msg("fares.fresh.unknown");
            };
            sb.append(esc(fresh)).append(".\n");
        }
        sb.append("\n").append(esc(msg("fares.commission"))).append("\n\n");
    }

    /** Airport choices (1.19) as a table. Never a link and never a Book entry, like the fare picks. */
    private void flightChoices(StringBuilder sb, FlightView v) {
        sb.append("### ").append(esc(choicesTitle(v))).append("\n\n");
        sb.append("| Airport | Price per person | Stops | Duration | Outbound | Return | Airline | Baggage | Why |\n");
        sb.append("|---|---|---|---|---|---|---|---|---|\n");
        String ns = msg("fares.not_stated");
        for (FlightView.ChoiceRow c : v.choiceRows()) {
            FlightView.FareRow r = c.row();
            String price = msg("fares.per_person", r.price()) + (r.priceConverted() == null ? "" : " (" + r.priceConverted() + ")");
            String fresh = switch (r.freshnessKey()) {
                case "fares.fresh.hours" -> msg("fares.fresh.hours", r.freshnessHours());
                case "fares.fresh.live" -> msg("fares.fresh.live");
                default -> msg("fares.fresh.unknown");
            };
            String source = r.sourceKey() == null ? "" : msg(r.sourceKey()) + ", ";
            String airport = c.airport() + (c.city() == null ? "" : ", " + c.city())
                    + (c.datesDiffer() ? ", " + msg("fares.choices.dates_differ") : "");
            String why = String.join(", ", c.reasonKeys().stream().map(k -> msg(k)).toList());
            sb.append("| ").append(cell(airport)).append(" | ").append(cell(price + " (" + source + fresh + ")"))
                    .append(" | ").append(cell(choiceStops(r))).append(" | ").append(cell(choiceDuration(c)))
                    .append(" | ").append(cell(choiceTimes(r.out(), ns))).append(" | ")
                    .append(cell(choiceTimes(r.back(), ns))).append(" | ").append(cell(choiceCarriers(r, ns)))
                    .append(" | ").append(cell(r.bags() == null ? ns : r.bags())).append(" | ").append(cell(why))
                    .append(" |\n");
        }
        sb.append("\n");
    }

    private static String choicesTitle(FlightView v) {
        return v.choicesCountry() == null ? msg("fares.choices.title.generic")
                : msg("fares.choices.title", v.choicesCountry());
    }

    private static String choiceStops(FlightView.FareRow r) {
        String ns = msg("fares.not_stated");
        String out = r.out() == null || r.out().stops() == null ? ns : r.out().stops()
                + (r.out().via() == null ? "" : " via " + r.out().via());
        if (r.back() == null) {
            return out;
        }
        return out + " / " + (r.back().stops() == null ? ns : r.back().stops()
                + (r.back().via() == null ? "" : " via " + r.back().via()));
    }

    private static String choiceDuration(FlightView.ChoiceRow c) {
        String ns = msg("fares.not_stated");
        String out = c.durationOut() == null ? ns : c.durationOut();
        return c.durationBack() == null ? out : out + " / " + c.durationBack();
    }

    private static String choiceTimes(FlightView.FareLegView l, String ns) {
        if (l == null) {
            return ns;
        }
        return (l.departIso() == null ? ns : l.departIso()) + " - " + (l.arriveIso() == null ? ns : l.arriveIso());
    }

    private static String choiceCarriers(FlightView.FareRow r, String ns) {
        String o = r.out() == null || r.out().carriers() == null ? ns : r.out().carriers();
        if (r.back() == null || r.back().carriers() == null || r.back().carriers().equals(o)) {
            return o;
        }
        return o + " / " + r.back().carriers();
    }

    private static String fareLeg(FlightView.FareLegView l) {
        String ns = msg("fares.not_stated");
        List<String> parts = new java.util.ArrayList<>();
        if (l.carriers() != null) {
            parts.add(l.carriers());
        }
        parts.add(l.route() != null ? l.route() : ns);
        parts.add((l.stops() != null ? l.stops() : ns) + (l.via() != null ? " via " + l.via() : ""));
        parts.add("depart " + (l.departIso() != null ? l.departIso() : ns));
        parts.add("arrive " + (l.arriveIso() != null ? l.arriveIso() : ns));
        return esc(String.join(", ", parts));
    }

    private void flights(StringBuilder sb, PlanResult r) {
        var f = r.flights();
        if (f == null) {
            return;
        }
        FlightView v = FlightView.of(f, new LinkHelper(policy), fmt, FlightView.isRuleBased(r), FlightView.destinationCountry(r));
        sb.append("## Flights\n\n");
        sb.append("_").append(esc(v.dataBadgeText())).append(". ").append(esc(v.disclaimer())).append("_\n\n");
        if (v.researchLine() != null) {
            sb.append(esc(v.researchLine())).append("\n\n");
        }
        if (v.openJawSuggestion() != null) {
            sb.append("> ").append(esc(v.openJawSuggestion())).append("\n\n");
        }
        if (v.showNotice()) {
            sb.append("> ").append(esc(v.notice())).append("\n\n");
        }
        if (v.showFares()) {
            farePicks(sb, v);
        }
        if (v.showChoices()) {
            flightChoices(sb, v);
        }
        if (v.showPicks()) {
            sb.append("### Picks\n\n");
            for (FlightView.Pick p : v.picks()) {
                sb.append("- **").append(esc(p.title())).append(":** ");
                if (p.row() == null) {
                    sb.append("none. ").append(esc(p.noneText())).append("\n");
                    continue;
                }
                FlightView.Row row = p.row();
                if (!row.carriersVia().isEmpty()) {
                    sb.append(esc(row.carriersVia())).append(", ");
                }
                sb.append(priceCell(row)).append(", ").append(esc(row.stops())).append(", ")
                        .append(esc(row.duration())).append(", ").append(esc(row.comfortText())).append(", ")
                        .append(esc(row.valueText())).append("\n");
                if (row.sourceLine() != null) {
                    sb.append("  - ").append(esc(row.sourceLine())).append("\n");
                }
                if (row.evidenceLine() != null) {
                    sb.append("  - ").append(esc(row.evidenceLine())).append("\n");
                }
                for (String why : row.reasons()) {
                    sb.append("  - ").append(esc(why)).append("\n");
                }
            }
            sb.append("\n");
        }
        if (v.summary() != null) {
            sb.append("**Summary** (").append(esc(v.summaryTag())).append("): ").append(esc(v.summary()))
                    .append("\n\n");
        }
        if (!v.rows().isEmpty()) {
            sb.append("### Comparison\n\n");
            sb.append("| Option | Carriers | Via | Stops | Duration | Longest layover | Overnight | Red-eye | Bags "
                    + "| Price | Value | Comfort |\n|---|---|---|---|---|---|---|---|---|---|---|---|\n");
            for (FlightView.Row row : v.rows()) {
                sb.append("| ").append(cell(row.labelsText().isEmpty() ? "Option" : row.labelsText()))
                        .append(" | ").append(cell(row.carriers())).append(" | ").append(cell(row.via()))
                        .append(" | ").append(cell(row.stops())).append(" | ").append(cell(row.duration()))
                        .append(" | ").append(cell(row.longestLayover())).append(" | ").append(cell(row.overnight()))
                        .append(" | ").append(cell(row.redEye())).append(" | ").append(cell(row.bags()))
                        .append(" | ").append(priceCell(row))
                        .append(" | ").append(row.value() == null ? FlightView.NOT_SCORED : row.value())
                        .append(" | ").append(row.comfort() == null ? FlightView.NOT_SCORED : row.comfort()).append(" |\n");
            }
            sb.append("\n");
            boolean header = false;
            for (FlightView.Row row : v.rows()) {
                if (row.observations().isEmpty()) {
                    continue;
                }
                if (!header) {
                    sb.append("### Price sources (unverified)\n\n");
                    header = true;
                }
                sb.append("- **").append(esc(row.labelsText().isEmpty() ? "Option" : row.labelsText())).append("**\n");
                for (FlightView.Obs ob : row.observations()) {
                    sb.append("  - ").append(esc(ob.amountSeen())).append(" **Unverified**");
                    if (ob.outlier()) {
                        sb.append(" (ignored, outlier)");
                    }
                    if (ob.time() != null) {
                        sb.append(", ").append(esc(ob.time()));
                    }
                    if (ob.link() != null) {
                        sb.append(", ").append(render(ob.link()));
                    }
                    if (ob.detail() != null) {
                        sb.append(" (").append(esc(ob.detail())).append(")");
                    }
                    if (ob.detail() != null) {
                        sb.append(" (").append(esc(ob.detail())).append(")");
                    }
                    if (ob.context() != null) {
                        sb.append(" - \"").append(esc(ob.context())).append("\"");
                    }
                    sb.append("\n");
                }
            }
            if (header) {
                sb.append("\n");
            }
        }
        linkList(sb, "Compare on all engines", f.searchLinks(), false);
        linkList(sb, "Check airlines directly (official sites, check fare and bag rules)", f.airlineLinks(), false);
        bullets(sb, "Tips", f.tips());
        if (!v.airportComparison().isEmpty()) {
            sb.append("### Nearby airports compared\n\n| Airport | Lowest seen | Median seen | Prices | Non-stop | Seen on |\n|---|---|---|---|---|---|\n");
            for (FlightView.CompRow c : v.airportComparison()) {
                sb.append("| ").append(cell(c.airport())).append(" | ").append(cell(c.low())).append(" | ")
                        .append(cell(c.median())).append(" | ").append(cell(c.count())).append(" | ")
                        .append(cell(c.nonstop())).append(" | ").append(cell(c.sources())).append(" |\n");
            }
            sb.append("\n_Unverified prices seen online; a missing price means none was found._\n\n");
        }
        if (!v.routeInfo().isEmpty()) {
            sb.append("### Route information\n\n");
            for (FlightView.RouteLine ri : v.routeInfo()) {
                sb.append("- ").append(esc(ri.text()));
                if (ri.link() != null) {
                    sb.append(" ").append(render(ri.link()));
                }
                sb.append("\n");
            }
            sb.append("\n");
        }
        if (v.researchNote() != null) {
            sb.append("_").append(esc(v.researchNote())).append("_\n\n");
        }
        if (v.routeFacts() != null) {
            sb.append("_").append(esc(v.routeFacts())).append("_\n\n");
        }
    }

    /** Every non-quoted price carries an explicit Unverified marker. */
    private static String priceCell(FlightView.Row row) {
        String text = cell(row.price());
        if (row.basisBadge() != null && row.hasPrice() && row.basisBadge().startsWith("Estimate (")) {
            text += " [" + cell(row.basisBadge()) + "]";
        }
        if (row.priceRange() != null) {
            text += " (" + cell(row.priceRange()) + ")";
        }
        return row.unverified() ? text + " **Unverified**" : text;
    }

    private void hotels(StringBuilder sb, PlanResult r) {
        var h = r.hotels();
        if (h == null) {
            return;
        }
        sb.append("## Hotels\n\n");
        aiHeader(sb, h.contentOrigin(), AiLabels.HOTELS_NOTE);
        for (CityStay s : nz(h.cityStays())) {
            sb.append("### ").append(esc(s.city())).append(" (").append(esc(fmt.date(s.checkIn()))).append(" to ")
                    .append(esc(fmt.date(s.checkOut()))).append(")\n\n");
            googleHotels(sb, s);
            for (HotelRecommendation rec : nz(s.recommendations())) {
                sb.append("- ").append(ai.isAi(rec.aiGenerated()) ? AiLabels.MD_ITEM_MARK + " " : "")
                        .append("**").append(esc(rec.name())).append("**");
                if (rec.stars() != null) {
                    sb.append(" (").append(rec.stars()).append(" stars)");
                }
                if (rec.pricePerNight() != null) {
                    sb.append(" - ").append(esc(fmt.money(rec.pricePerNight()))).append(" per night");
                }
                if (rec.why() != null) {
                    sb.append(". ").append(esc(rec.why()));
                }
                for (Link l : nz(rec.links())) {
                    linkInline(sb, l, false);
                }
                placeMark(sb, rec.verification());
                verifyInline(sb, ai.showItemNote(rec.aiGenerated(), rec.verification()) ? rec.aiGenerated() : null,
                        rec.verifyLinks());
                sb.append("\n");
            }
            linkList(sb, "Search", s.searchLinks(), false);
            sb.append("\n");
        }
        sb.append("_Prices stay indicative: live prices and availability cannot be verified for free._\n\n");
        osmLine(sb, ai.osmHotels(h));
    }

    // ---- Google places (contract 1.23)

    private void googleHotels(StringBuilder sb, CityStay s) {
        List<HotelRecommendation> list = nz(s.googleHotels()).stream().filter(java.util.Objects::nonNull)
                .filter(h -> h.google() != null || h.name() != null).toList();
        if (list.isEmpty()) {
            return;
        }
        sb.append("**Real hotels from Google:**\n\n");
        for (HotelRecommendation h : list) {
            sb.append("- **").append(esc(h.name())).append("**");
            googleFacts(sb, h.google());
            sb.append("\n");
            for (Link l : nz(h.links())) {
                policy.toView(l, false).ifPresent(v -> sb.append("  - ").append(render(v)).append("\n"));
            }
        }
        sb.append("\n");
    }

    private void googleRestaurants(StringBuilder sb, List<Restaurant> restaurants) {
        boolean any = false;
        for (Restaurant rest : nz(restaurants)) {
            if (rest == null || rest.google() == null) {
                continue;
            }
            if (!any) {
                sb.append("**Restaurants from Google:**\n\n");
                any = true;
            }
            sb.append("- **").append(esc(rest.name())).append("**");
            googleFacts(sb, rest.google());
            sb.append("\n");
        }
        if (any) {
            sb.append("\n");
        }
    }

    private void placesToVisit(StringBuilder sb, PlanResult r) {
        var p = r.placesToVisit();
        if (p == null || !notEmpty(p.cities())) {
            return;
        }
        sb.append("## Places to visit\n\n");
        for (PlanResult.CityPlaces c : p.cities()) {
            if (c == null) {
                continue;
            }
            sb.append("### ").append(esc(c.city())).append("\n\n");
            for (String heading : new String[] {"Top attractions", "Hidden gems"}) {
                List<PlanResult.Attraction> list = "Top attractions".equals(heading) ? c.top() : c.gems();
                if (!notEmpty(list)) {
                    continue;
                }
                sb.append("**").append(heading).append(":**\n\n");
                for (PlanResult.Attraction a : list) {
                    if (a == null) {
                        continue;
                    }
                    sb.append("- **").append(esc(a.name())).append("**");
                    googleFacts(sb, a.google());
                    sb.append("\n");
                }
                sb.append("\n");
            }
        }
        line(sb, p.attribution());
    }

    /** Rating line, summary with its three required parts, excerpts and the attribution, links only if valid. */
    private void googleFacts(StringBuilder sb, PlanResult.GooglePlaceFacts facts) {
        GooglePlaceView g = new LinkHelper(policy).google(facts);
        if (g == null) {
            return;
        }
        StringBuilder head = new StringBuilder();
        if (g.rating() != null) {
            head.append(' ').append(g.rating());
        }
        if (g.reviews() != null) {
            head.append(' ').append(g.reviews());
        }
        if (g.price() != null && !g.price().isBlank()) {
            head.append(", ").append(esc(g.price()));
        }
        sb.append(head);
        if (g.maps() != null) {
            sb.append(" (").append(render(g.maps())).append(")");
        }
        if (g.summary() != null) {
            sb.append("\n  - ").append(esc(g.summary().text())).append(" _").append(esc(g.summary().disclosure()))
                    .append("_ ").append(render(g.summary().reviews())).append(" ").append(render(g.summary().flag()));
        }
        if (!g.excerpts().isEmpty()) {
            sb.append("\n  - ").append(GooglePlaceView.EXCERPTS_HEADING).append(":");
            for (GooglePlaceView.Excerpt e : g.excerpts()) {
                sb.append("\n    - ").append(esc(e.text()));
                if (e.author() != null) {
                    sb.append(" ").append(e.authorLink() == null ? "by " + esc(e.author())
                            : "[by " + esc(e.author()) + "](" + e.authorLink().url().replace("(", "%28")
                                    .replace(")", "%29") + ")");
                }
            }
        }
        sb.append("\n  - _").append(GooglePlaceView.ATTRIBUTION).append("_");
    }

    /** Verification result of one place, in plain words. UNCHECKED and null print nothing. */
    private void placeMark(StringBuilder sb, PlanResult.PlaceVerification v) {
        if (ai.isVerified(v)) {
            sb.append(" _(").append(v.osmLink() != null ? "Found on OpenStreetMap" : "Confirmed by a source page")
                    .append(v.checkedOn() == null || v.checkedOn().isBlank() ? "" : " " + esc(fmt.date(v.checkedOn())))
                    .append(")_");
        } else if (ai.isDistrict(v)) {
            sb.append(" _(").append(AiLabels.DISTRICT_TEXT).append(")_");
        } else if (ai.isNotFound(v)) {
            sb.append(" **").append(AiLabels.NOT_FOUND_TEXT).append("**");
        }
    }

    private void osmLine(StringBuilder sb, boolean show) {
        if (show) {
            sb.append("_").append(AiLabels.OSM_ATTRIBUTION).append(" - https://www.openstreetmap.org/copyright_\n\n");
        }
    }

    private void itinerary(StringBuilder sb, PlanResult r) {
        var it = r.itinerary();
        if (it == null) {
            return;
        }
        sb.append("## Itinerary\n\n");
        aiHeader(sb, it.contentOrigin(), AiLabels.ITINERARY_NOTE);
        ItineraryView iv = ItineraryView.of(r, new LinkHelper(policy));
        if (iv.noRestaurantNote() != null) {
            sb.append("_").append(esc(iv.noRestaurantNote())).append("_\n\n");
        }
        for (ItineraryDay d : nz(it.days())) {
            sb.append("### Day ").append(d.dayNumber() == null ? "" : d.dayNumber()).append(": ")
                    .append(esc(fmt.date(d.date()))).append(", ").append(esc(d.city())).append(" - ")
                    .append(esc(d.theme())).append("\n\n");
            int dayIdx = nz(it.days()).indexOf(d);
            for (ItineraryView.Row row : iv.day(dayIdx).rows()) {
                if (row.meal() != null) {
                    sb.append("- ").append(esc(row.meal().text())).append("\n");
                    continue;
                }
                ItineraryItem i = row.item();
                sb.append("- ").append(ai.showItemNote(i.aiGenerated(), i.verification()) ? AiLabels.MD_ITEM_MARK + " " : "")
                        .append(i.startTime() != null ? esc(i.startTime()) + " " : "")
                        .append("**").append(esc(i.title())).append("**");
                if (i.description() != null) {
                    sb.append(" - ").append(esc(i.description()));
                }
                if (i.openingHoursHint() != null) {
                    sb.append(" _(").append(esc(i.openingHoursHint())).append(")_");
                }
                if (i.place() != null) {
                    linkInline(sb, i.place().mapLink(), false);
                }
                if ("EVENT".equals(i.itemKind())) {
                    sb.append(" _(Event)_");
                }
                if (i.eventSource() != null) {
                    Link ev = new Link(i.eventSource().url(), "Organiser's page", "INFO", i.eventSource().domain(),
                            i.eventSource().trust(), true, null);
                    sb.append(" - Organiser's page:");
                    linkInline(sb, ev, false);
                }
                placeMark(sb, i.verification());
                verifyInline(sb, ai.showItemNote(i.aiGenerated(), i.verification()) ? i.aiGenerated() : null,
                        i.verifyLinks());
                sb.append("\n");
            }
            sb.append("\n");
        }
        bullets(sb, "Local transport tips", it.localTransportTips());
        osmLine(sb, ai.osmItinerary(it));
    }

    private void food(StringBuilder sb, PlanResult r) {
        var d = r.dining();
        if (d == null) {
            return;
        }
        sb.append("## Food\n\n");
        aiHeader(sb, d.contentOrigin(), AiLabels.DINING_NOTE);
        line(sb, d.dietSummary());
        if (notEmpty(d.restaurants())) {
            sb.append("| Restaurant | City | Cuisine | Diet | Price | Notes | Check |\n|---|---|---|---|---|---|---|\n");
            for (Restaurant rest : d.restaurants()) {
                sb.append("| ").append(ai.showItemNote(rest) ? AiLabels.MD_ITEM_MARK + " " : "").append(cell(rest.name())).append(" | ").append(cell(rest.city())).append(" | ")
                        .append(cell(rest.cuisine())).append(" | ")
                        .append(cell(fmt.join(rest.dietTags()) + (rest.dietConfidence() == null ? ""
                                : " (" + fmt.label(rest.dietConfidence()) + ")")))
                        .append(" | ").append(cell(fmt.priceLevel(rest.priceLevel()))).append(" | ")
                        .append(cell(rest.notes() == null ? "" : rest.notes()));
                StringBuilder mark = new StringBuilder();
                placeMark(mark, rest.verification());
                sb.append(mark.toString().replace("|", "%7C")).append(" |");
                StringBuilder chk = new StringBuilder();
                verifyInline(chk, ai.showItemNote(rest) ? rest.aiGenerated() : null, rest.verifyLinks());
                sb.append(chk.toString().replace("|", "%7C").strip()).append(" |\n");
            }
            sb.append("\n");
            restaurantDetails(sb, r);
            googleRestaurants(sb, d.restaurants());
        }
        if (notEmpty(d.phrases())) {
            sb.append("### Useful phrases\n\n");
            for (var p : d.phrases()) {
                sb.append("- ").append(esc(p.phrase())).append(" - ").append(esc(p.translation())).append("\n");
            }
            sb.append("\n");
        }
        bullets(sb, "Tips", d.tips());
        osmLine(sb, ai.osmDining(d));
        if (d.attribution() != null) {
            sb.append("_").append(esc(d.attribution())).append("_\n\n");
        }
    }

    /** Meal slots, diet evidence, menu and sourced review lines (contract 1.4), all null-tolerant. */
    private void restaurantDetails(StringBuilder sb, PlanResult r) {
        DiningView dv = DiningView.of(r, new LinkHelper(policy), fmt);
        for (DiningView.Group g : dv.groups()) {
            for (DiningView.Entry e : g.entries()) {
                Restaurant rest = e.restaurant();
                List<String> lines = new java.util.ArrayList<>();
                if (g.label() != null && dv.grouped()) {
                    lines.add(esc(g.label()) + (e.walkText().isEmpty() ? "" : ": " + esc(e.walkText())));
                }
                if (rest.verification() != null) {
                    rest.verification().dietEvidence().forEach(ev -> lines.add("Diet evidence: " + esc(ev)));
                }
                if (e.menu() != null) {
                    lines.add(esc(e.menu().heading()));
                    if (e.menu().priceText() != null) {
                        lines.add(esc(e.menu().priceText()));
                    }
                    for (DiningView.DishView dish : e.menu().dishes()) {
                        lines.add("Dish: " + esc(dish.name()) + (dish.fits().isEmpty() ? "" : " (fits: " + esc(dish.fits()) + ")"));
                    }
                    if (e.menu().dishes().isEmpty() && !e.menu().mentions().isEmpty()) {
                        lines.add(esc(e.menu().mentions()));
                    }
                }
                if (!e.reviews().isEmpty()) {
                    lines.add("What reviewers say:");
                    for (DiningView.ReviewView rv : e.reviews()) {
                        lines.add("  - " + esc(rv.text()) + " (Source: " + esc(rv.sourceTitle())
                                + (rv.date().isEmpty() ? "" : ", " + esc(rv.date())) + ")");
                    }
                }
                if (!lines.isEmpty()) {
                    sb.append("- **").append(esc(rest.name())).append("**\n");
                    for (String l : lines) {
                        sb.append("  - ").append(l.stripLeading().startsWith("- ") ? l.stripLeading().substring(2) : l)
                                .append("\n");
                    }
                }
            }
        }
        sb.append("\n");
    }

    private void budget(StringBuilder sb, PlanResult r) {
        var b = r.budget();
        if (b == null) {
            return;
        }
        sb.append("## Budget\n\n");
        if (ai.isIncomplete(b)) {
            sb.append("> **INCOMPLETE:** ").append(AiLabels.INCOMPLETE_NOTE).append("\n\n");
        }
        if (ai.hasNotEstimated(b)) {
            sb.append("**Not estimated:**\n\n");
            for (String c : b.notEstimated()) {
                sb.append("- ").append(esc(fmt.label(c))).append(" (").append(AiLabels.NOT_ESTIMATED_REASON)
                        .append(")\n");
            }
            sb.append("\n");
        }
        var lean = b.leanPlan();
        if (lean != null) {
            sb.append("### As planned\n\n");
            if (b.fitExplanation() != null && !b.fitExplanation().isBlank()) {
                sb.append(esc(b.fitExplanation())).append("\n\n");
            }
        }
        budgetLines(sb, b.lines());
        sb.append("- **Total estimated:** ").append(esc(fmt.money(b.totalEstimated()))).append("\n");
        sb.append("- **Total within your budget scope:** ").append(esc(fmt.money(b.totalInScope()))).append("\n");
        sb.append("- **Your budget:** ").append(esc(fmt.money(b.budgetTotal()))).append("\n");
        boolean over = "OVER".equals(b.status());
        sb.append(over ? "- **Over budget by:** " : "- **Difference:** ")
                .append(esc(over ? fmt.moneyAbs(b.difference()) : fmt.money(b.difference()))).append(" (")
                .append(esc(fmt.label(b.status()))).append(ai.isIncomplete(b) ? ", not a saving" : "")
                .append(")\n");
        if (ai.intercityAtRisk(b)) {
            sb.append("- Within budget before travel between cities; see the warning.\n");
        }
        sb.append("\n");
        bullets(sb, "OVER".equals(b.status()) ? "Ways to close the gap (rough planning figures)" : "Savings tips",
                b.savingsTips());
        if (lean != null) {
            leanPlan(sb, b, lean);
        }
    }

    private void budgetLines(StringBuilder sb, java.util.List<BudgetLine> lines) {
        sb.append("| Category | Description | Amount | Basis | In budget |\n|---|---|---|---|---|\n");
        for (BudgetLine l : nz(lines)) {
            sb.append("| ").append(cell(fmt.label(l.category()))).append(" | ").append(cell(l.description()))
                    .append(ai.isRough(l) ? " (" + AiLabels.ROUGH_BADGE.toLowerCase() + ")" : "")
                    .append(l.unitNote() == null || l.unitNote().isBlank() ? "" : " [" + cell(l.unitNote()) + "]")
                    .append(" | ").append(cell(fmt.money(l.amount()))).append(" | ").append(cell(fmt.label(l.basis())))
                    .append(" | ").append(Boolean.FALSE.equals(l.inScope()) ? "no" : "yes").append(" |\n");
        }
        sb.append("\n");
    }

    private void leanPlan(StringBuilder sb, PlanResult.BudgetSection b, PlanResult.LeanPlan lean) {
        sb.append("### Lean version\n\n");
        sb.append("The whole trip at the cheapest sensible level, with your dates unchanged (rough planning figures, not quotes).\n\n");
        budgetLines(sb, lean.lines());
        sb.append("- **Total within your budget scope:** ").append(esc(fmt.money(lean.totalInScope()))).append(" (")
                .append(esc(fmt.label(lean.status()))).append(", ")
                .append(lean.shareOfBudgetPct() != null ? lean.shareOfBudgetPct() : fmt.percentUncapped(lean.totalInScope(), b.budgetTotal()))
                .append("% of your budget)\n\n");
        if (notEmpty(lean.tradeOffs())) {
            sb.append("**What changes:**\n\n");
            for (var t : lean.tradeOffs()) {
                sb.append("- ").append(esc(t.text()));
                if (t.saving() != null) {
                    sb.append(" (about ").append(esc(fmt.money(t.saving()))).append(" less)");
                }
                sb.append("\n");
            }
            sb.append("\n");
        }
        if (lean.trueMinimumStatement() != null && !lean.trueMinimumStatement().isBlank()) {
            sb.append("> ").append(esc(lean.trueMinimumStatement())).append("\n\n");
        }
        if (lean.shorterTrip() != null) {
            var st = lean.shorterTrip();
            sb.append("**A shorter trip could fit:** ").append(st.newNights()).append(" nights, ending ")
                    .append(esc(fmt.date(st.suggestedEndDate()))).append(" (about ").append(esc(fmt.money(st.totalInScope())))
                    .append("). ").append(esc(st.note())).append("\n\n");
        }
        if (b.minimumEstimate() != null) {
            boolean low = b.minimumNote() != null && b.minimumNote().startsWith("Lowest plausible");
            sb.append(low ? "**Lowest plausible for these dates:** " : "**Realistic minimum for these dates:** ").append(esc(fmt.money(b.minimumEstimate()))).append("\n\n");
        }
        if (lean.introText() != null && !lean.introText().isBlank()) {
            sb.append(Boolean.TRUE.equals(lean.introAiGenerated()) ? "_AI-written, verify:_ " : "").append(esc(lean.introText())).append("\n\n");
        }
    }

    private void checklist(StringBuilder sb, PlanResult r) {
        var c = r.checklist();
        if (c == null) {
            return;
        }
        sb.append("## Checklist\n\n");
        if (notEmpty(c.timeline())) {
            sb.append("### Timeline\n\n");
            for (TimelineItem t : c.timeline()) {
                sb.append("- [ ] ").append(esc(fmt.date(t.dueDate()))).append(t.relative() == null ? "" : " (" + esc(t.relative()) + ")")
                        .append(": ").append(esc(t.task())).append("\n");
            }
            sb.append("\n");
        }
        for (var p : nz(c.packingList())) {
            sb.append("### Packing: ").append(esc(p.category())).append("\n\n");
            for (String item : nz(p.items())) {
                sb.append("- [ ] ").append(esc(item)).append("\n");
            }
            sb.append("\n");
        }
        bullets(sb, "Documents to carry", c.documentsToCarry());
    }

    private void essentials(StringBuilder sb, PlanResult r) {
        var e = r.essentials();
        if (e == null) {
            return;
        }
        sb.append("## Essentials\n\n");
        if (e.insurance() != null) {
            sb.append("- **Insurance:** ").append(esc(e.insurance().minCoverage())).append(" ")
                    .append(esc(e.insurance().notes())).append("\n");
        }
        if (e.money() != null) {
            sb.append("- **Money:** ").append(esc(e.money().localCurrency())).append(". ")
                    .append(esc(e.money().cashVsCard())).append(" ").append(esc(e.money().tipping())).append("\n");
        }
        if (e.weather() != null) {
            sb.append("- **Weather:** ").append(esc(e.weather().summary())).append("\n");
        }
        if (e.power() != null) {
            sb.append("- **Power:** ").append(esc(fmt.join(e.power().plugTypes()))).append(", ")
                    .append(esc(e.power().voltage())).append("\n");
        }
        if (e.transitPass() != null) {
            var tp = e.transitPass();
            sb.append("- **Transit pass:** ").append(esc(tp.name())).append(", ").append(esc(fmt.money(tp.price()))).append(" per ")
                    .append("CALENDAR_MONTH".equals(tp.period()) ? "calendar month" : esc(tp.period())).append(". ")
                    .append(esc(tp.coverage())).append(" Checked ").append(esc(fmt.date(tp.lastChecked()))).append(".\n");
        }
        sb.append("\n");
        if (notEmpty(e.emergencyNumbers())) {
            sb.append("### Emergency numbers\n\n");
            for (var n : e.emergencyNumbers()) {
                sb.append("- ").append(esc(n.service())).append(": ").append(esc(n.number())).append("\n");
            }
            sb.append("\n");
        }
        bullets(sb, "Customs and etiquette", e.customsEtiquette());
        bullets(sb, "Other entry requirements", e.otherEntryRequirements());
        sources(sb, "Sources", e.sources(), false);
    }

    // ------------------------------------------------------------------ helpers

    /** "> AI-written, verify." plus the fixed notice for AI_DRAFT tabs; a neutral rule-based line otherwise. */
    private void aiHeader(StringBuilder sb, String origin, String note) {
        if (ai.isAiDraft(origin)) {
            sb.append(AiLabels.MD_PREFIX).append(" ").append(esc(note)).append("\n\n");
        } else {
            sb.append("_").append(AiLabels.RULES_BADGE).append("_\n\n");
        }
    }

    /** Verify links of an AI item, validated and relabelled through the same helper the templates use. */
    private void verifyInline(StringBuilder sb, Boolean aiGenerated, List<Link> verify) {
        for (LinkView v : new LinkHelper(policy).verify(verify)) {
            sb.append(" ").append(render(v));
        }
    }

    private void bullets(StringBuilder sb, String heading, List<String> items) {
        if (!notEmpty(items)) {
            return;
        }
        sb.append("### ").append(heading).append("\n\n");
        for (String i : items) {
            sb.append("- ").append(esc(i)).append("\n");
        }
        sb.append("\n");
    }

    private void line(StringBuilder sb, String text) {
        if (text != null && !text.isBlank()) {
            sb.append(esc(text)).append("\n\n");
        }
    }

    private void linkList(StringBuilder sb, String heading, List<Link> links, boolean visa) {
        if (!notEmpty(links)) {
            return;
        }
        boolean any = false;
        for (Link l : links) {
            Optional<LinkView> v = policy.toView(l, visa);
            if (v.isPresent()) {
                if (!any) {
                    sb.append("**").append(heading).append(":**\n\n");
                    any = true;
                }
                sb.append("- ").append(render(v.get())).append("\n");
            }
        }
        if (any) {
            sb.append("\n");
        }
    }

    private void linkBullet(StringBuilder sb, String label, Link link, boolean visa) {
        policy.toView(link, visa).ifPresent(v -> sb.append("- ").append(esc(label)).append(": ")
                .append(render(v)).append("\n"));
    }

    private void linkInline(StringBuilder sb, Link link, boolean visa) {
        policy.toView(link, visa).ifPresent(v -> sb.append(" (").append(render(v)).append(")"));
    }

    private void sources(StringBuilder sb, String heading, List<PlanResult.Source> sources, boolean visa) {
        if (!notEmpty(sources)) {
            return;
        }
        boolean any = false;
        for (PlanResult.Source s : sources) {
            Link l = new Link(s.url(), s.title(), "INFO", s.domain(), s.trust(), true, null);
            Optional<LinkView> v = policy.toView(l, visa);
            if (v.isPresent()) {
                if (!any) {
                    sb.append("### ").append(heading).append("\n\n");
                    any = true;
                }
                sb.append("- ").append(render(v.get())).append("\n");
            }
        }
        if (any) {
            sb.append("\n");
        }
    }

    private String render(LinkView v) {
        String url = v.url().replace("(", "%28").replace(")", "%29");
        String text = "[" + esc(v.label()) + "](" + url + ")";
        if ("UNOFFICIAL".equals(v.warning())) {
            text += " **(unofficial site: verify)**";
        } else if (v.official()) {
            text += " (official)";
        }
        return text;
    }

    /** Escapes Markdown special characters in model-written text (and flattens line breaks). */
    static String esc(String s) {
        if (s == null) {
            return "";
        }
        StringBuilder sb = new StringBuilder(s.length() + 8);
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            switch (c) {
                case '\\', '*', '_', '[', ']', '<', '>', '|', '`', '#' -> sb.append('\\').append(c);
                case '\n', '\r', '\t' -> sb.append(' ');
                default -> {
                    if (!Character.isISOControl(c)) {
                        sb.append(c);
                    }
                }
            }
        }
        return sb.toString().strip();
    }

    private static String cell(String s) {
        return esc(s);
    }

    private static boolean notEmpty(List<?> l) {
        return l != null && !l.isEmpty();
    }

    private static <T> List<T> nz(List<T> l) {
        return l == null ? List.of() : l;
    }

    @SuppressWarnings("unused")
    private static String money(Money m) {
        return m == null ? "" : String.valueOf(m.amount());
    }
}
