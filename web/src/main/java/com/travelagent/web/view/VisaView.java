package com.travelagent.web.view;

import com.travelagent.web.contract.Link;
import com.travelagent.web.contract.PlanResult;
import com.travelagent.web.contract.PlanResult.FactRef;
import com.travelagent.web.contract.PlanResult.NationalityEntry;
import com.travelagent.web.contract.PlanResult.RequiredDocument;
import com.travelagent.web.contract.PlanResult.TravelerVisa;
import com.travelagent.web.contract.PlanResult.VisaSection;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * Presentation model of the Visa tab and of the "Entry at a glance" blocks (contract 1.3). Every value is
 * derived here so templates only use {@code th:text}. All URLs go through {@link LinkHelper} (LinkPolicy),
 * every field of the contract may be null (older JSON), and labels come from fixed tables so model text never
 * decides how a fact is classified. Dataset-derived facts are never presented as official.
 */
public record VisaView(
        boolean present,
        List<EntryRow> entry,
        boolean datasetUsed,
        EntryDataView dataInfo,
        List<Notice> notices,
        boolean showCandidates,
        List<LinkView> candidates,
        List<StepRow> steps,
        List<FeeRow> fees,
        List<TimelineRow> timeline,
        List<Checklist> checklists,
        boolean multipleChecklists,
        List<TipRow> tips,
        List<ExtraItem> extraItems,
        FundsView funds,
        List<LiveRow> live,
        List<LinkView> officialNotices,
        String explanation,
        String explanationOrigin,
        String kbVersion,
        boolean kbWarning,
        FactView processingFact) {

    public static final String DATASET_ATTRIBUTION = "Entry-type data: passport-index-dataset (MIT licence), derived "
            + "from Passport Index (passportindex.org). Indicative only; official sources prevail.";
    public static final String CHECKER_LABEL = "Check on Passport Index visa checker (indicative, not official)";
    public static final String NOT_DETERMINED = "Not determined, verify at the official source";
    public static final String GUIDANCE_NOTE = "The app gives guidance, not legal advice, and cannot promise a visa.";
    public static final String TICKS_NOTE = "Ticks are saved in this browser only and never sent to the server";

    static final Pattern KEY_PATTERN = Pattern.compile("^[A-Za-z0-9_.:-]{1,160}$");
    private static final Pattern REF = Pattern.compile("^[A-Za-z0-9_-]{1,32}$");
    private static final Pattern DOC_ID = Pattern.compile("^[A-Za-z0-9_.:-]{1,80}$");
    private static final Pattern CODE = Pattern.compile("^[A-Za-z]{2,3}$");
    private static final Pattern LICENCE = Pattern.compile("^[A-Za-z0-9 .+-]{1,24}$");

    private static final Set<String> VISA_WARNING_CODES = Set.of(
            "ENTRY_DATA_UNAVAILABLE", "ENTRY_DATA_STALE", "RESIDENCE_MAY_CHANGE_RULE", "VISA_DATA_CONFLICT",
            "ENTRY_NOT_ADMITTED", "VISA_KB_UNAVAILABLE", "VISA_KB_STALE", "VISA_SOURCE_CHANGED",
            "VISA_SOURCE_UNAVAILABLE", "PASSPORT_VALIDITY", "PERMIT_EXPIRES_DURING_TRIP", "VISA_TIME_SHORT",
            "FUNDS_PLAN_MISMATCH", "VISA_EXPLAIN_RULE_BASED");

    private static final List<String> GROUP_ORDER = List.of("IDENTITY", "APPLICATION", "TRAVEL", "ACCOMMODATION",
            "FINANCES", "INSURANCE", "TIES", "PURPOSE", "MINORS", "PREVIOUS_TRAVEL", "OTHER");
    private static final Map<String, String> GROUP_LABEL = Map.ofEntries(
            Map.entry("IDENTITY", "Identity and passport"), Map.entry("APPLICATION", "Application"),
            Map.entry("TRAVEL", "Travel bookings"), Map.entry("ACCOMMODATION", "Accommodation"),
            Map.entry("FINANCES", "Finances"), Map.entry("INSURANCE", "Insurance"),
            Map.entry("TIES", "Ties to your home country"), Map.entry("PURPOSE", "Purpose of the trip"),
            Map.entry("MINORS", "Minors"), Map.entry("PREVIOUS_TRAVEL", "Previous travel and visas"),
            Map.entry("OTHER", "Other"));

    public static final VisaView EMPTY = new VisaView(false, List.of(), false, null, List.of(), false, List.of(),
            List.of(), List.of(), List.of(), List.of(), false, List.of(), List.of(), null, List.of(), List.of(),
            null, "AI_DRAFT", null, false, null);

    // ------------------------------------------------------------------ view records

    /** Provenance badge of one fact. {@code source} is never set for dataset-derived facts. */
    public record FactView(
            String originLabel,
            String originClass,
            LinkView source,
            String dateText,
            boolean stale,
            boolean unverified) {
    }

    public record NatRow(String code, String name, String label, String css, String limit, boolean best) {
    }

    public record EntryRow(
            String ref,
            String name,
            String catKey,
            String label,
            String css,
            String limit,
            String originKind,
            String originText,
            String originCss,
            LinkView officialSource,
            String dateText,
            boolean stale,
            List<NatRow> nationalities,
            String nationalityText,
            String destination,
            LinkView checker,
            List<String> notes,
            boolean notDetermined) {
    }

    public record EntryDataView(
            String sourceLabel, String dataDate, String licence, boolean stale, boolean termsNotVerified,
            LinkView attribution) {
    }

    public record Notice(String code, String cssClass, String icon, String label, String message, String who) {
    }

    public record StepRow(String title, String detail, LinkView link, String kindLabel, FactView fact) {
    }

    public record FeeRow(String label, String amount, boolean providerSeeLink, String per, String appliesTo,
                         String note, FactView fact) {
    }

    public record TimelineRow(String date, String label, String kindLabel, boolean overdue, FactView fact) {
    }

    public record DocItem(
            String name,
            String appliesTo,
            String detail,
            String tip,
            String statusKey,
            String statusLabel,
            String statusClass,
            List<String> prepareTips,
            FactView fact,
            String key) {
    }

    public record DocGroupView(String label, List<DocItem> items) {
    }

    public record Checklist(String paneId, String title, boolean all, int count, List<DocGroupView> groups) {
    }

    public record TipRow(String title, String text, String who, List<LinkView> links, FactView fact) {
    }

    public record ExtraItem(String text, FactView fact) {
    }

    public record FundsView(
            String budget, String perPersonPerDay, String estimate, String reference, String statusLabel,
            String statusClass, boolean sourced, FactView fact) {
    }

    public record LiveRow(LinkView link, String statusKey, String statusLabel, String statusClass,
                          String checkedLive, String detail) {
    }

    // ------------------------------------------------------------------ builder

    public static VisaView of(PlanResult plan, Map<String, String> names, String jobId, LinkHelper links, Fmt fmt) {
        if (plan == null || plan.visa() == null) {
            return EMPTY;
        }
        VisaSection v = plan.visa();
        Map<String, String> nm = names == null ? Map.of() : names;
        List<PlanResult.Warning> warnings = plan.overview() == null || plan.overview().warnings() == null
                ? List.of() : plan.overview().warnings().stream().filter(Objects::nonNull).toList();
        Builder b = new Builder(v, nm, jobId, links, fmt, warnings);
        return b.build();
    }

    private static final class Builder {
        private final VisaSection v;
        private final Map<String, String> names;
        private final String jobId;
        private final LinkHelper links;
        private final Fmt fmt;
        private final List<PlanResult.Warning> warnings;

        Builder(VisaSection v, Map<String, String> names, String jobId, LinkHelper links, Fmt fmt,
                List<PlanResult.Warning> warnings) {
            this.v = v;
            this.names = names;
            this.jobId = jobId == null ? "nojob" : jobId;
            this.links = links;
            this.fmt = fmt;
            this.warnings = warnings;
        }

        VisaView build() {
            List<EntryRow> entry = entryRows();
            boolean datasetUsed = v.entryData() != null || entry.stream().anyMatch(e -> "DATASET".equals(e.originKind()));
            var app = v.application();
            boolean confirmed = app != null && Boolean.TRUE.equals(app.channelConfirmed());
            List<LinkView> candidates = app == null ? List.of() : links.allVisa(app.candidates());
            boolean showCandidates = app != null && Boolean.FALSE.equals(app.channelConfirmed())
                    && !candidates.isEmpty();
            boolean kbWarning = warnings.stream().anyMatch(
                    w -> "VISA_KB_STALE".equals(w.code()) || "VISA_KB_UNAVAILABLE".equals(w.code()));
            String co = v.contentOrigin();
            List<Checklist> cls = checklists(entry);
            return new VisaView(true, entry, datasetUsed, dataInfo(), notices(), showCandidates && !confirmed,
                    candidates, steps(), fees(), timeline(), cls, cls.size() > 1, tips(),
                    extraItems(), funds(), liveRows(), officialNotices(),
                    blankToNull(v.explanation()), "RULES".equals(co) ? "RULES" : "AI_DRAFT",
                    blankToNull(v.kbVersion()), kbWarning, v.processingTime() == null ? null
                            : fact(v.processingTime().fact()));
        }

        // ---------------- entry at a glance

        private List<EntryRow> entryRows() {
            List<EntryRow> rows = new ArrayList<>();
            for (TravelerVisa tv : nz(v.perTraveler())) {
                if (tv == null) {
                    continue;
                }
                rows.add(entryRow(tv));
            }
            return rows;
        }

        private EntryRow entryRow(TravelerVisa tv) {
            Cat cat = classify(tv.requirement());
            FactRef f = tv.fact();
            String origin = f == null || f.origin() == null ? "" : f.origin();
            String kind;
            String text;
            String css = "text-bg-light border";
            LinkView source = null;
            String dateText = "";
            if (cat.key().equals("unknown")) {
                kind = "NONE";
                text = NOT_DETERMINED;
            } else if ("DATASET".equals(origin)) {
                kind = "DATASET";
                String date = v.entryData() != null && notBlank(v.entryData().dataDate())
                        ? fmt.date(v.entryData().dataDate()) : (f.lastChecked() != null ? fmt.date(f.lastChecked()) : "unknown");
                text = "Indicative: Passport Index dataset (" + licence() + "), last updated " + date;
                css = "text-bg-secondary origin-dataset";
            } else if ("CURATED".equals(origin) || "FETCHED".equals(origin)) {
                kind = "OFFICIAL";
                source = f.source() == null ? null : links.source(f.source(), true);
                text = "FETCHED".equals(origin) ? "Read from the official page" : "Curated from the official source";
                dateText = f.lastChecked() == null ? "" : fmt.date(f.lastChecked());
                if (source == null) {
                    text = "Source not recorded, verify at the official source";
                }
            } else {
                kind = "OTHER";
                text = "No recorded source, verify at the official source";
            }
            boolean stale = (f != null && Boolean.TRUE.equals(f.stale()))
                    || ("DATASET".equals(kind) && v.entryData() != null && Boolean.TRUE.equals(v.entryData().stale()));

            List<NatRow> nats = new ArrayList<>();
            List<String> codes = new ArrayList<>();
            for (NationalityEntry n : nz(tv.byNationality())) {
                if (n == null || n.nationality() == null || !CODE.matcher(n.nationality()).matches()) {
                    continue;
                }
                String code = n.nationality().toUpperCase(Locale.ROOT);
                Cat nc = classify(n.requirement());
                boolean best = tv.bestNationality() != null && tv.bestNationality().equalsIgnoreCase(code)
                        && tv.byNationality().size() > 1;
                nats.add(new NatRow(code, countryName(code), nc.label(), nc.css(), limit(nc, n.maxStayDays()), best));
                codes.add(code);
            }
            LinkView checker = checker(tv.checkerLink());
            return new EntryRow(tv.travelerRef(), fmt.who(names, tv.travelerRef()), cat.key(), cat.label(),
                    cat.css(), limit(cat, tv.maxStayDays()), kind, text, css, source, dateText, stale, nats,
                    String.join(", ", codes), countryName(v.destinationCountry()), checker,
                    rowNotes(tv.travelerRef()), cat.key().equals("unknown"));
        }

        private String licence() {
            var d = v.entryData();
            return d != null && d.licence() != null && LICENCE.matcher(d.licence()).matches() ? d.licence() : "MIT";
        }

        private LinkView checker(Link l) {
            LinkView lv = links.view(l);
            if (lv == null || lv.domain() == null) {
                return null;
            }
            String d = lv.domain();
            return d.equals("passportindex.org") || d.endsWith(".passportindex.org") ? lv : null;
        }

        private List<String> rowNotes(String ref) {
            List<String> out = new ArrayList<>();
            for (var w : warnings) {
                String c = w.code();
                if (c == null || w.message() == null) {
                    continue;
                }
                boolean mine = w.travelerRefs() == null || w.travelerRefs().isEmpty() || w.travelerRefs().contains(ref);
                if (("RESIDENCE_MAY_CHANGE_RULE".equals(c) || "ENTRY_NOT_ADMITTED".equals(c)
                        || "VISA_DATA_CONFLICT".equals(c)) && mine || "ENTRY_DATA_STALE".equals(c)) {
                    out.add(w.message());
                }
            }
            return out;
        }

        private EntryDataView dataInfo() {
            var d = v.entryData();
            if (d == null) {
                return null;
            }
            LinkView a = links.view(d.attributionLink());
            return new EntryDataView(d.sourceLabel(), notBlank(d.dataDate()) ? fmt.date(d.dataDate()) : "",
                    licence(), Boolean.TRUE.equals(d.stale()), !Boolean.TRUE.equals(d.upstreamTermsVerified()), a);
        }

        // ---------------- notices

        private List<Notice> notices() {
            List<Notice> out = new ArrayList<>();
            for (var w : warnings) {
                if (w.code() == null || !VISA_WARNING_CODES.contains(w.code())) {
                    continue;
                }
                out.add(new Notice(w.code(), fmt.severityClass(w.severity()), fmt.severityIcon(w.severity()),
                        fmt.label(w.severity()), w.message(),
                        w.travelerRefs() == null || w.travelerRefs().isEmpty() ? ""
                                : fmt.whoList(names, w.travelerRefs())));
            }
            return out;
        }

        // ---------------- facts

        FactView fact(FactRef f) {
            if (f == null) {
                return new FactView("No source recorded", "text-bg-secondary", null, "", false, true);
            }
            String origin = f.origin() == null ? "" : f.origin();
            String label;
            String css = "text-bg-light border";
            switch (origin) {
                case "CURATED" -> label = "Curated";
                case "FETCHED" -> label = "Read from the official page";
                case "DATASET" -> {
                    label = "Indicative dataset, not official";
                    css = "text-bg-secondary origin-dataset";
                }
                case "RULE" -> label = "Calculated rule";
                case "PLAN" -> label = "From your plan";
                case "SEARCH" -> {
                    label = "Web search, verify";
                    css = "text-bg-warning";
                }
                case "AI_EXPLANATION" -> {
                    label = AiLabels.HEADER_BADGE;
                    css = "text-bg-warning";
                }
                default -> {
                    label = "No source recorded";
                    css = "text-bg-secondary";
                }
            }
            LinkView src = "DATASET".equals(origin) || f.source() == null ? null : links.source(f.source(), true);
            String date = "";
            if (f.lastChecked() != null && !f.lastChecked().isBlank()) {
                date = ("FETCHED".equals(origin) ? "Read from the official page on " : "Checked ")
                        + fmt.date(f.lastChecked());
            }
            boolean needsSource = Set.of("CURATED", "FETCHED", "SEARCH", "AI_EXPLANATION", "").contains(origin);
            boolean unverified = needsSource && src == null
                    || "SEARCH".equals(origin) || "AI_EXPLANATION".equals(origin);
            return new FactView(label, css, src, date, Boolean.TRUE.equals(f.stale()), unverified);
        }

        // ---------------- steps, fees, timeline, tips, extras, funds

        private List<StepRow> steps() {
            List<PlanResult.VisaStep> list = new ArrayList<>(nz(v.steps()).stream().filter(Objects::nonNull).toList());
            list.sort(Comparator.comparing(s -> s.order() == null ? Integer.MAX_VALUE : s.order()));
            List<StepRow> out = new ArrayList<>();
            for (var s : list) {
                out.add(new StepRow(s.title(), s.detail(), links.visa(s.link()), stepKind(s.kind()),
                        s.fact() == null ? null : fact(s.fact())));
            }
            return out;
        }

        private List<FeeRow> fees() {
            List<FeeRow> out = new ArrayList<>();
            for (var f : nz(v.fees())) {
                if (f == null) {
                    continue;
                }
                boolean see = "PROVIDER_SEE_LINK".equals(f.amountKind());
                out.add(new FeeRow(f.label(), see ? "" : fmt.money(f.fee()), see,
                        f.per() == null ? "" : fmt.label(f.per()).toLowerCase(Locale.ROOT),
                        fmt.whoList(names, f.appliesTo()), f.note(), f.fact() == null ? null : fact(f.fact())));
            }
            return out;
        }

        private List<TimelineRow> timeline() {
            List<PlanResult.VisaTimelineItem> list = new ArrayList<>(
                    nz(v.timeline()).stream().filter(Objects::nonNull).toList());
            list.sort(Comparator.comparing(t -> t.date() == null ? "9999-99-99" : t.date()));
            List<TimelineRow> out = new ArrayList<>();
            for (var t : list) {
                String k = t.kind() == null ? "" : t.kind();
                boolean overdue = Boolean.TRUE.equals(t.overdue())
                        || (t.overdue() == null && (k.equals("BOOK_APPOINTMENT") || k.equals("LATEST"))
                        && fmt.isOverdue(t.date()));
                out.add(new TimelineRow(fmt.date(t.date()), t.label(), timelineKind(k), overdue,
                        t.fact() == null ? null : fact(t.fact())));
            }
            return out;
        }

        private List<TipRow> tips() {
            List<TipRow> out = new ArrayList<>();
            for (var t : nz(v.tips())) {
                if (t != null) {
                    out.add(new TipRow(t.title(), t.text(), fmt.whoList(names, t.travelerRefs()),
                            links.allVisa(t.links()), t.fact() == null ? null : fact(t.fact())));
                }
            }
            return out;
        }

        private List<ExtraItem> extraItems() {
            List<ExtraItem> out = new ArrayList<>();
            for (var i : nz(v.extraOfficialItems())) {
                if (i != null && notBlank(i.text())) {
                    out.add(new ExtraItem(i.text(), fact(i.fact())));
                }
            }
            return out;
        }

        private FundsView funds() {
            var f = v.fundsCheck();
            if (f == null) {
                return null;
            }
            FactView fv = fact(f.fact());
            boolean sourced = f.reference() != null && fv.source() != null && !fv.unverified();
            String status = f.status() == null ? "VERIFY" : f.status();
            String label = "Verify with the official source";
            String css = "text-bg-info";
            if (sourced && "MEETS".equals(status)) {
                label = "Meets the sourced reference";
                css = "text-bg-success";
            } else if (sourced && "BELOW".equals(status)) {
                label = "Below the sourced reference: verify";
                css = "text-bg-warning";
            }
            return new FundsView(fmt.money(f.planBudget()), fmt.money(f.perPersonPerDay()),
                    fmt.money(f.planEstimate()), f.reference() == null ? "" : fmt.money(f.reference()), label, css,
                    sourced, fv);
        }

        // ---------------- live-check status per source

        private List<LiveRow> liveRows() {
            boolean changed = hasWarning("VISA_SOURCE_CHANGED");
            boolean unavailable = hasWarning("VISA_SOURCE_UNAVAILABLE");
            Map<String, FactRef> bySource = new LinkedHashMap<>();
            Map<String, PlanResult.Source> srcs = new LinkedHashMap<>();
            for (FactRef f : allFacts()) {
                if (f == null || f.source() == null || f.source().url() == null || "DATASET".equals(f.origin())) {
                    continue;
                }
                FactRef prev = bySource.get(f.source().url());
                if (prev == null || "FETCHED".equals(f.origin())) {
                    bySource.put(f.source().url(), f);
                }
                srcs.putIfAbsent(f.source().url(), f.source());
            }
            for (var s : nz(v.sources())) {
                if (s != null && s.url() != null) {
                    srcs.putIfAbsent(s.url(), s);
                }
            }
            List<LiveRow> out = new ArrayList<>();
            for (var e : srcs.entrySet()) {
                LinkView lv = links.source(e.getValue(), true);
                if (lv == null) {
                    continue;
                }
                FactRef f = bySource.get(e.getKey());
                boolean fetched = f != null && "FETCHED".equals(f.origin());
                String key;
                String label;
                String css;
                String detail;
                String checkedLive = "";
                if (fetched) {
                    String when = liveTime(f.source().accessedAt());
                    checkedLive = "Checked live" + (when.isEmpty() ? "" : " at " + when);
                    detail = "";
                    if (changed) {
                        key = "CHANGED";
                        label = "Changed since last review: verify";
                        css = "text-bg-warning";
                    } else {
                        key = "UNCHANGED";
                        label = "Unchanged";
                        css = "text-bg-success";
                    }
                } else if (!lv.official()) {
                    key = "SKIPPED";
                    label = "Skipped: link only";
                    css = "text-bg-secondary";
                    detail = "Not read live; open it yourself.";
                } else if (unavailable) {
                    key = "UNAVAILABLE";
                    label = "Blocked or unreachable";
                    css = "text-bg-warning";
                    detail = "The page could not be read live. " + (f != null && f.lastChecked() != null
                            ? "Curated list last checked " + fmt.date(f.lastChecked()) + "." : "Verify it yourself.");
                } else {
                    key = "NOT_READ";
                    label = "Not read live";
                    css = "text-bg-secondary";
                    detail = f != null && f.lastChecked() != null
                            ? "Curated list last checked " + fmt.date(f.lastChecked()) + "." : "";
                }
                out.add(new LiveRow(lv, key, label, css, checkedLive, detail));
                if (out.size() >= 12) {
                    break;
                }
            }
            return out;
        }

        private boolean hasWarning(String code) {
            return warnings.stream().anyMatch(w -> code.equals(w.code()));
        }

        private List<FactRef> allFacts() {
            List<FactRef> out = new ArrayList<>();
            nz(v.perTraveler()).forEach(t -> add(out, t == null ? null : t.fact()));
            nz(v.steps()).forEach(s -> add(out, s == null ? null : s.fact()));
            nz(v.fees()).forEach(s -> add(out, s == null ? null : s.fact()));
            nz(v.documents()).forEach(s -> add(out, s == null ? null : s.fact()));
            nz(v.timeline()).forEach(s -> add(out, s == null ? null : s.fact()));
            nz(v.tips()).forEach(s -> add(out, s == null ? null : s.fact()));
            nz(v.extraOfficialItems()).forEach(s -> add(out, s == null ? null : s.fact()));
            if (v.processingTime() != null) {
                add(out, v.processingTime().fact());
            }
            if (v.fundsCheck() != null) {
                add(out, v.fundsCheck().fact());
            }
            return out;
        }

        private static void add(List<FactRef> l, FactRef f) {
            if (f != null) {
                l.add(f);
            }
        }

        private List<LinkView> officialNotices() {
            Map<String, LinkView> out = new LinkedHashMap<>();
            var app = v.application();
            if (app != null) {
                put(out, links.visa(app.officialInfoLink()));
            }
            links.sources(v.sources(), true).forEach(l -> put(out, l));
            for (FactRef f : allFacts()) {
                if (f.source() != null && !"DATASET".equals(f.origin())) {
                    put(out, links.source(f.source(), true));
                }
            }
            return out.values().stream().limit(8).toList();
        }

        private static void put(Map<String, LinkView> m, LinkView l) {
            if (l != null && l.official()) {
                m.putIfAbsent(l.url(), l);
            }
        }

        // ---------------- checklists

        private List<Checklist> checklists(List<EntryRow> entry) {
            List<RequiredDocument> docs = nz(v.documents()).stream().filter(Objects::nonNull).toList();
            if (docs.isEmpty()) {
                return List.of();
            }
            List<Checklist> out = new ArrayList<>();
            List<String> refs = new ArrayList<>();
            for (EntryRow e : entry) {
                if (e.ref() != null && !refs.contains(e.ref())) {
                    refs.add(e.ref());
                }
            }
            int idx = 0;
            for (String ref : refs) {
                out.add(checklist("visa-cl-" + idx++, fmt.who(names, ref), ref, false, docs));
            }
            if (refs.size() != 1) {
                out.add(checklist("visa-cl-" + idx, "All travelers", "all", true, docs));
            }
            return out;
        }

        private Checklist checklist(String paneId, String title, String ref, boolean all, List<RequiredDocument> docs) {
            Map<String, List<DocItem>> byGroup = new LinkedHashMap<>();
            GROUP_ORDER.forEach(g -> byGroup.put(g, new ArrayList<>()));
            int count = 0;
            for (RequiredDocument d : docs) {
                if (!all && !applies(d, ref)) {
                    continue;
                }
                String g = d.group() != null && byGroup.containsKey(d.group()) ? d.group() : "OTHER";
                byGroup.get(g).add(docItem(d, ref, all));
                count++;
            }
            List<DocGroupView> groups = new ArrayList<>();
            for (var e : byGroup.entrySet()) {
                if (!e.getValue().isEmpty()) {
                    groups.add(new DocGroupView(GROUP_LABEL.get(e.getKey()), e.getValue()));
                }
            }
            return new Checklist(paneId, title, all, count, groups);
        }

        private static boolean applies(RequiredDocument d, String ref) {
            List<String> a = d.appliesTo();
            return a == null || a.isEmpty() || a.stream().anyMatch(x -> "ALL".equalsIgnoreCase(x) || ref.equals(x));
        }

        private DocItem docItem(RequiredDocument d, String ref, boolean all) {
            String st = status(d);
            boolean everyone = d.appliesTo() == null || d.appliesTo().isEmpty()
                    || d.appliesTo().stream().anyMatch("ALL"::equalsIgnoreCase);
            return new DocItem(d.name(), all && !everyone ? fmt.whoList(names, d.appliesTo()) : "", d.detail(),
                    d.tips(), st, statusLabel(st), statusClass(st), d.prepareTips().stream().limit(3).toList(),
                    fact(d.fact()), key(ref, d));
        }

        private String key(String ref, RequiredDocument d) {
            String id = d.id() != null && DOC_ID.matcher(d.id()).matches() ? d.id()
                    : "n" + Integer.toHexString(String.valueOf(d.name()).hashCode());
            String r = REF.matcher(ref).matches() ? ref : "x";
            String key = jobId + ":" + r + ":" + id;
            return KEY_PATTERN.matcher(key).matches() ? key : null;
        }

        private static String status(RequiredDocument d) {
            String s = d.status();
            if (s != null && Set.of("REQUIRED", "LIKELY", "OPTIONAL", "VERIFY").contains(s)) {
                return s;
            }
            return Boolean.FALSE.equals(d.required()) ? "OPTIONAL" : "REQUIRED";
        }
    }

    // ------------------------------------------------------------------ small helpers

    record Cat(String key, String label, String css) {
    }

    static Cat classify(String requirement) {
        String r = requirement == null ? "" : requirement;
        return switch (r) {
            case "VISA_FREE" -> new Cat("free", "Visa free", "entry-free");
            case "NOT_REQUIRED_RESIDENT" -> new Cat("free", "No visa needed (citizen or resident)", "entry-free");
            case "VISA_ON_ARRIVAL" -> new Cat("voa", "Visa on arrival", "entry-voa");
            case "EVISA", "ETA_REQUIRED" -> new Cat("evisa", "eVisa or eTA", "entry-evisa");
            case "VISA_REQUIRED" -> new Cat("visa", "Embassy visa", "entry-visa");
            case "NO_ADMISSION" -> new Cat("noadm", "No admission", "entry-noadm");
            default -> new Cat("unknown", "Not determined", "entry-unknown");
        };
    }

    private static String limit(Cat cat, Integer days) {
        if (cat.key().equals("noadm") || cat.key().equals("unknown")) {
            return "";
        }
        if (days != null && days >= 1 && days <= 3650) {
            return "up to " + days + " days";
        }
        return "verify the length of stay";
    }

    static String countryName(String code) {
        if (code == null || !CODE.matcher(code).matches()) {
            return code == null ? "" : code;
        }
        String c = code.toUpperCase(Locale.ROOT);
        String name = code.length() == 2 ? Locale.of("", c).getDisplayCountry(Locale.ENGLISH) : "";
        return name.isBlank() || name.equals(c) ? c : name + " (" + c + ")";
    }

    private static String stepKind(String k) {
        return switch (k == null ? "" : k) {
            case "CHECK" -> "Check";
            case "FORM" -> "Form";
            case "APPOINTMENT" -> "Appointment";
            case "DOCUMENTS" -> "Documents";
            case "BIOMETRICS" -> "Biometrics";
            case "PAYMENT" -> "Payment";
            case "TRACK" -> "Track";
            case "COLLECT" -> "Collect";
            default -> "";
        };
    }

    private static String timelineKind(String k) {
        return switch (k) {
            case "EARLIEST" -> "Earliest";
            case "BOOK_APPOINTMENT" -> "Book appointment";
            case "LATEST" -> "Latest";
            case "TRAVEL" -> "Travel";
            default -> "";
        };
    }

    private static String statusLabel(String s) {
        return switch (s) {
            case "REQUIRED" -> "Required";
            case "LIKELY" -> "Likely";
            case "OPTIONAL" -> "Optional";
            default -> "Verify";
        };
    }

    private static String statusClass(String s) {
        return "doc-status-" + s.toLowerCase(Locale.ROOT);
    }

    /** "2026-11-30T10:16:00Z" becomes "30 Nov, 10:16 UTC". */
    static String liveTime(String iso) {
        if (iso == null || iso.isBlank()) {
            return "";
        }
        Fmt f = new Fmt();
        String t = f.dateTime(iso.endsWith("Z") ? iso.substring(0, iso.length() - 1) : iso);
        return iso.endsWith("Z") ? t + " UTC" : t;
    }

    private static boolean notBlank(String s) {
        return s != null && !s.isBlank();
    }

    private static String blankToNull(String s) {
        return notBlank(s) ? s : null;
    }

    private static <T> List<T> nz(List<T> l) {
        return l == null ? List.of() : l;
    }
}
