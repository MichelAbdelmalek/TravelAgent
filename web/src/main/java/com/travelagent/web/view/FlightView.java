package com.travelagent.web.view;

import com.travelagent.web.contract.Money;
import com.travelagent.web.contract.PlanResult;
import com.travelagent.web.contract.PlanResult.FlightOption;
import com.travelagent.web.contract.PlanResult.FlightPicks;
import com.travelagent.web.contract.PlanResult.FlightResearch;
import com.travelagent.web.contract.PlanResult.FlightSection;
import com.travelagent.web.contract.PlanResult.FlightSegment;
import com.travelagent.web.contract.PlanResult.PriceObservation;
import java.time.Duration;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;

/**
 * Presentation model of the Flights tab (contract 1.1). Every value is derived here so the template only does
 * {@code th:text}. All URLs go through {@link LinkHelper} (LinkPolicy), and every field may be null (old JSON).
 * Prices that are not {@code QUOTED} are always shown as "from X" with an Unverified marker.
 */
public record FlightView(
        String dataBadgeText,
        String dataBadgeClass,
        String researchLine,
        boolean showPicks,
        List<Pick> picks,
        String summary,
        String summaryTag,
        List<Row> rows,
        List<LinkView> engines,
        List<LinkView> airlines,
        String routeFacts,
        String routeAttribution,
        String openJawSuggestion,
        List<RouteLine> routeInfo,
        List<CompRow> airportComparison,
        String researchNote,
        List<FareRow> fareRows,
        String notice,
        List<ChoiceRow> choiceRows,
        String choicesCountry) {

    public static final String DISCLAIMER = "Prices come from public web pages and search snippets. They are not "
            + "live quotes and may be outdated or wrong. Confirm on the airline or booking site.";

    /** True when the plan carries a SUMMARY_RULE_BASED warning (no LLM wrote the summary). */
    public static boolean isRuleBased(PlanResult plan) {
        return plan != null && plan.overview() != null && plan.overview().warnings() != null
                && plan.overview().warnings().stream()
                .anyMatch(w -> w != null && w.code() != null && w.code().endsWith("SUMMARY_RULE_BASED"));
    }

    public String disclaimer() {
        return DISCLAIMER;
    }

    public boolean anyObservations() {
        return rows.stream().anyMatch(r -> !r.observations().isEmpty());
    }

    /** 1.17: true when the plan carries fare picks; the template then shows the picks block. */
    public boolean showFares() {
        return fareRows != null && !fareRows.isEmpty();
    }

    /** 1.19: true when the agent sent a notice about the airport search (plain text, never markup). */
    public boolean showNotice() {
        return notice != null && !notice.isBlank();
    }

    /** 1.19: true when there is at least one airport choice to list. */
    public boolean showChoices() {
        return choiceRows != null && !choiceRows.isEmpty();
    }

    /**
     * 1.19: one airport choice. {@code row} is a normal fare row, so the price, source, age, stops, carriers, bags and
     * the Book decision (provenance check, or agent-side link) are the same code as for the three picks.
     */
    public record ChoiceRow(String airport, String city, FareRow row, List<String> reasonKeys, String durationOut,
                            String durationBack, boolean datesDiffer, boolean chosen) {
    }

    /** 1.17: one direction of a fare pick. A value is a formatted string, or null for "not stated". */
    public record FareLegView(String route, String depart, String arrive, String stops, String via,
                              String carriers, String departIso, String arriveIso) {
    }

    /** 1.17: one fare pick card. Keys are message keys, resolved in the template. */
    public record FareRow(String id, List<String> labelKeys, String sourceKey, String price, String priceConverted,
                          FareLegView out, FareLegView back, String bags, String freshnessKey, Long freshnessHours,
                          LinkView book, boolean bookViaAgent) {
    }

    private static final List<String> FARE_LABELS = List.of("BEST_BALANCE", "CHEAPEST", "NON_STOP");
    private static final List<String> FARE_SOURCES = List.of("AVIASALES_CACHED", "DUFFEL_LIVE");
    /** The Book button needs a host match, not just a valid URL. */
    private static final List<String> BOOK_HOSTS = List.of("www.aviasales.com");

    static List<FareRow> fareRows(FlightSection f, LinkHelper links, Fmt fmt, Instant now) {
        if (f == null || f.farePicks() == null) {
            return List.of();
        }
        List<FareRow> out = new ArrayList<>();
        for (PlanResult.FarePick p : f.farePicks()) {
            FareRow r = fareRow(p, links, fmt, now);
            if (r != null) {
                out.add(r);
            }
        }
        return out;
    }

    private static final List<String> RANK_REASONS = List.of("CHEAPEST", "FEWEST_STOPS", "BEST_PER_HOUR");
    private static final int MAX_CHOICES = 6;

    /** 1.19: the airport choices as table rows. Unknown rank reasons are dropped; a choice without a price is skipped. */
    static List<ChoiceRow> choiceRows(FlightSection f, LinkHelper links, Fmt fmt, Instant now) {
        if (f == null || f.flightChoices() == null) {
            return List.of();
        }
        List<ChoiceRow> out = new ArrayList<>();
        for (PlanResult.FlightChoice c : f.flightChoices()) {
            if (c == null || out.size() >= MAX_CHOICES) {
                continue;
            }
            FareRow r = fareRow(c.pick(), links, fmt, now);
            if (r == null) {
                continue;
            }
            List<String> reasons = c.rankReasons() == null ? List.<String>of() : c.rankReasons().stream()
                    .filter(RANK_REASONS::contains).distinct().map(k -> "fares.reason." + k).toList();
            String back = c.pick().inbound() == null ? null : minutes(c.pick().inbound().durationMinutes(), fmt);
            out.add(new ChoiceRow(c.airportIata(), c.airportCity() == null || c.airportCity().isBlank() ? null
                    : c.airportCity(), r, reasons,
                    c.pick().outbound() == null ? null : minutes(c.pick().outbound().durationMinutes(), fmt), back,
                    Boolean.TRUE.equals(c.datesDiffer()),
                    f.chosenFlightId() != null && f.chosenFlightId().equals(c.pick().id())));
        }
        return out;
    }

    private static String minutes(Integer m, Fmt fmt) {
        String t = fmt.duration(m);
        return t.isEmpty() ? null : t;
    }

    /** One fare row from a pick, or null when the pick has no usable price. */
    private static FareRow fareRow(PlanResult.FarePick p, LinkHelper links, Fmt fmt, Instant now) {
        {
            if (p == null || p.pricePerPerson() == null || p.pricePerPerson().amount() == null) {
                return null;
            }
            List<String> labelKeys = p.labels() == null ? List.<String>of() : p.labels().stream()
                    .filter(FARE_LABELS::contains).map(l -> "fares.label." + l).toList();
            String sourceKey = p.source() != null && FARE_SOURCES.contains(p.source())
                    ? "fares.source." + p.source() : null;
            String price = fmt.money(p.pricePerPerson());
            String converted = p.priceConverted() == null || p.priceConverted().amount() == null
                    || java.util.Objects.equals(p.priceConverted().currency(), p.pricePerPerson().currency())
                    ? null : fmt.money(p.priceConverted());
            String freshKey;
            Long hours = null;
            if ("DUFFEL_LIVE".equals(p.source())) {
                freshKey = "fares.fresh.live";
            } else {
                hours = hoursSince(p.seenAt(), now);
                freshKey = hours == null ? "fares.fresh.unknown" : "fares.fresh.hours";
            }
            LinkView book = null;
            if (!Boolean.TRUE.equals(p.bookViaAgent()) && p.bookLink() != null) {
                LinkView lv = links.view(p.bookLink());
                if (lv != null && lv.url() != null && lv.url().startsWith("https://") && lv.domain() != null
                        && BOOK_HOSTS.contains(lv.domain().toLowerCase(Locale.ROOT))) {
                    book = lv;
                }
            }
            return new FareRow(p.id(), labelKeys, sourceKey, price, converted, leg(p.outbound(), fmt),
                    leg(p.inbound(), fmt), bags(p), freshKey, hours, book, Boolean.TRUE.equals(p.bookViaAgent()));
        }
    }

    private static Long hoursSince(String iso, Instant now) {
        if (iso == null || iso.isBlank()) {
            return null;
        }
        try {
            long h = Duration.between(Instant.parse(iso), now).toHours();
            return h < 0 ? null : h;
        } catch (DateTimeParseException e) {
            return null;
        }
    }

    private static String bags(PlanResult.FarePick p) {
        List<String> parts = new ArrayList<>();
        if (p.checkedBagsIncluded() != null) {
            parts.add(p.checkedBagsIncluded() == 0 ? "No checked bag"
                    : p.checkedBagsIncluded() + " checked bag(s) per person");
        }
        if (p.cabinBagIncluded() != null) {
            parts.add(p.cabinBagIncluded() ? "cabin bag included" : "no cabin bag");
        }
        return parts.isEmpty() ? null : String.join(", ", parts);
    }

    private static FareLegView leg(PlanResult.FareLeg l, Fmt fmt) {
        if (l == null) {
            return null;
        }
        String route = l.fromIata() == null || l.toIata() == null ? null : l.fromIata() + " to " + l.toIata();
        String stops = l.stops() == null ? null : (l.stops() == 0 ? "Non-stop"
                : l.stops() + (l.stops() == 1 ? " stop" : " stops"));
        String via = l.viaIata() == null || l.viaIata().isEmpty() ? null : String.join(", ", l.viaIata());
        List<String> names = l.carrierNames() != null && !l.carrierNames().isEmpty() ? l.carrierNames() : l.carriers();
        String carriers = names == null || names.isEmpty() ? null : String.join(", ", names);
        String dep = l.departAtLocal() == null || l.departAtLocal().isBlank() ? null : fmt.dateTime(l.departAtLocal());
        String arr = l.arriveAtLocal() == null || l.arriveAtLocal().isBlank() ? null : fmt.dateTime(l.arriveAtLocal());
        return new FareLegView(route, dep, arr, stops, via, carriers, isoMinutes(l.departAtLocal()),
                isoMinutes(l.arriveAtLocal()));
    }

    /** "2027-05-12T08:35:00" becomes "2027-05-12 08:35"; anything else that is not a date-time is dropped. */
    private static String isoMinutes(String iso) {
        if (iso == null || iso.isBlank()) {
            return null;
        }
        try {
            String t = java.time.LocalDateTime.parse(iso.length() > 19 ? iso.substring(0, 19) : iso)
                    .format(java.time.format.DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm"));
            return t;
        } catch (DateTimeParseException e) {
            return null;
        }
    }

    public static final String NONE_PRICE = "No price found";

    /** One of the three pick cards: either an option or an explicit "none" message. */
    public record Pick(String key, String title, String icon, Row row, String noneText) {
    }

    /** 1.12: one line of route information from an airline's own page; never a fare or a schedule. */
    public record RouteLine(String text, LinkView link, String origin) {
    }

    /** 1.12: one airport of the stay city compared on the prices seen for it. */
    public record CompRow(String airport, String low, String median, String count, String nonstop, String sources) {
    }

    public record Fact(String icon, String label, String value) {
    }

    public record Obs(String amountSeen, String amountConverted, String domain, LinkView link, String time,
                      String method, String scope, String context, boolean outlier, boolean routeMinimum,
                      String detail) {
    }

    public record Row(
            FlightOption option,
            String id,
            String labelsText,
            String carriers,
            String via,
            String stops,
            String duration,
            String longestLayover,
            String overnight,
            String redEye,
            String bags,
            String price,
            String priceRange,
            boolean hasPrice,
            boolean unverified,
            String basisBadge,
            String basisClass,
            String sourceLine,
            Integer comfort,
            String comfortText,
            String valueText,
            Integer value,
            List<Fact> facts,
            List<String> reasons,
            List<Obs> observations,
            LinkView airlineLink,
            LinkView googleLink,
            LinkView tableLink,
            String evidenceLine) {

        public String carriersVia() {
            return via == null || via.isEmpty() ? carriers : carriers + " via " + via;
        }
    }

    private static final DateTimeFormatter SEEN = DateTimeFormatter.ofPattern("d MMM yyyy HH:mm", Locale.ENGLISH);

    /** Name of the destination country (first city of the plan) for the choices heading, or null. */
    public static String destinationCountry(PlanResult plan) {
        if (plan == null || plan.overview() == null || plan.overview().cityPlan() == null) {
            return null;
        }
        return plan.overview().cityPlan().stream().filter(Objects::nonNull)
                .map(PlanResult.CityPlan::country).filter(c -> c != null && !c.isBlank()).findFirst()
                .map(VisaView::countryName).filter(n -> !n.isBlank()).orElse(null);
    }

    public static FlightView of(FlightSection f, LinkHelper links, Fmt fmt, boolean ruleBased) {
        return of(f, links, fmt, ruleBased, null);
    }

    /** @param ruleBased true when the plan carries a SUMMARY_RULE_BASED warning (no LLM wrote the summary) */
    public static FlightView of(FlightSection f, LinkHelper links, Fmt fmt, boolean ruleBased, String country) {
        if (f == null) {
            return null;
        }
        List<FlightOption> options = f.options() == null ? List.of()
                : f.options().stream().filter(Objects::nonNull).toList();
        boolean openJaw = f.searchParams() != null && "OPEN_JAW".equals(f.searchParams().tripType());
        List<LinkView> engines = links.all(f.searchLinks());
        List<LinkView> airlines = links.all(f.airlineLinks());
        LinkView google = engines.stream().filter(FlightView::isGoogle).findFirst().orElse(null);

        List<Row> all = new ArrayList<>();
        for (FlightOption o : options) {
            all.add(row(o, links, fmt, airlines, google, openJaw));
        }
        List<Row> sorted = all.stream()
                .sorted(Comparator.comparing(Row::value, Comparator.nullsLast(Comparator.reverseOrder())))
                .toList();

        boolean anyPrice = all.stream().anyMatch(Row::hasPrice);
        boolean legacyAmadeus = "AMADEUS".equals(f.dataSource());
        String badge;
        String badgeClass;
        if (legacyAmadeus) {
            badge = "Live Amadeus test data";
            badgeClass = "text-bg-success";
        } else if (anyPrice) {
            badge = "Prices seen on the web, unverified";
            badgeClass = "text-bg-warning";
        } else {
            badge = "Search links only";
            badgeClass = "text-bg-secondary";
        }

        FlightPicks p = f.picks();
        boolean showPicks = p != null;
        List<Pick> picks = new ArrayList<>();
        if (showPicks) {
            picks.add(pick("CHEAPEST", "Cheapest", "bi-cash-coin", p.cheapestId(), all,
                    "No option has a price we could find, so there is no cheapest pick."));
            picks.add(pick("BEST_VALUE", "Best value", "bi-award", p.bestValueId(), all,
                    "Not enough price data to rank value."));
            picks.add(pick("MOST_COMFORTABLE", "Most comfortable", "bi-emoji-smile", p.mostComfortableId(), all,
                    "No option could be rated for comfort."));
        }

        String summary = f.picksSummary() == null || f.picksSummary().isBlank() ? null : f.picksSummary();
        String tag = summary == null ? null : (ruleBased ? "Rule-based" : "AI-written");

        var routeFacts = f.routeFacts();
        String routeText = null;
        String attribution = null;
        if (routeFacts != null) {
            List<String> parts = new ArrayList<>();
            if (routeFacts.distanceKm() != null) {
                parts.add("Distance about " + String.format(Locale.ENGLISH, "%,d", routeFacts.distanceKm()) + " km");
            }
            if (routeFacts.nonstopEstimateMinutes() != null) {
                parts.add("estimated non-stop time " + fmt.duration(routeFacts.nonstopEstimateMinutes()));
            }
            if (!parts.isEmpty()) {
                routeText = String.join(", ", parts);
            }
            attribution = routeFacts.attribution();
        }

        return new FlightView(badge, badgeClass, researchLine(f.research()), showPicks, picks, summary, tag,
                sorted, engines, airlines, routeText, attribution,
                f.openJawSuggestion() == null || f.openJawSuggestion().isBlank() ? null : f.openJawSuggestion(),
                routeInfo(f, links), comparison(f, fmt), researchNote(f.research()),
                fareRows(f, links, fmt, Instant.now()),
                f.flightNotice() == null || f.flightNotice().text() == null || f.flightNotice().text().isBlank()
                        ? null : f.flightNotice().text().strip(),
                choiceRows(f, links, fmt, Instant.now()), country);
    }

    private static List<RouteLine> routeInfo(FlightSection f, LinkHelper links) {
        if (f.routeInfo() == null) {
            return List.of();
        }
        List<RouteLine> out = new ArrayList<>();
        for (PlanResult.RouteInfoItem ri : f.routeInfo()) {
            if (ri == null || ri.kind() == null) {
                continue;
            }
            String who = ri.carrier() == null || ri.carrier().isBlank() ? "The airline" : ri.carrier();
            String text = switch (ri.kind()) {
                case "NONSTOP_STATED" -> who + " states a non-stop flight to " + nz(ri.airportIata());
                case "SERVES_AIRPORT" -> who + " flies to " + nz(ri.airportIata());
                case "CONNECTION_STATED" -> who + " states a connection via " + nz(ri.viaIata());
                default -> null;
            };
            if (text == null) {
                continue;
            }
            String origin = "OFFICIAL_PAGE".equals(ri.originKind()) ? "airline page" : "search result";
            String when = time(ri.accessedAt());
            out.add(new RouteLine(text + " (" + origin + (when == null ? "" : ", " + when) + "). Not a fare or a schedule.",
                    ri.source() == null ? null : links.source(ri.source(), false), origin));
        }
        return out;
    }

    private static String nz(String s) {
        return s == null || s.isBlank() ? "the destination" : s;
    }

    private static List<CompRow> comparison(FlightSection f, Fmt fmt) {
        if (f.airportComparison() == null) {
            return List.of();
        }
        List<CompRow> out = new ArrayList<>();
        for (PlanResult.AirportComparisonRow r : f.airportComparison()) {
            if (r == null || r.iata() == null) {
                continue;
            }
            String name = r.name() == null || r.name().isBlank() ? r.iata() : r.name() + " (" + r.iata() + ")";
            out.add(new CompRow(name,
                    r.low() == null ? "No price seen" : fmt.money(r.low()),
                    r.median() == null ? "n/a" : fmt.money(r.median()),
                    r.observationCount() == null ? "0" : String.valueOf(r.observationCount()),
                    r.nonstopStated() == null ? "not stated" : (r.nonstopStated() ? "stated" : "not stated"),
                    r.sourceDomains() == null ? "" : String.join(", ", r.sourceDomains())));
        }
        return out;
    }

    private static String researchNote(FlightResearch r) {
        if (r == null) {
            return null;
        }
        List<String> parts = new ArrayList<>();
        if (r.skipped() != null && !r.skipped().isEmpty()) {
            parts.add("Not read: " + String.join(", ", r.skipped().stream().filter(Objects::nonNull)
                    .map(x -> (x.domain() == null ? "a site" : x.domain()) + " (" + Fmt.humanize(x.reason()) + ")")
                    .distinct().limit(5).toList()));
        }
        if (Boolean.TRUE.equals(r.cached())) {
            parts.add("results reused from a recent search");
        }
        if (Boolean.TRUE.equals(r.degraded())) {
            parts.add("some sources could not be reached, so prices may be missing");
        }
        return parts.isEmpty() ? null : String.join("; ", parts);
    }

    private static String evidenceLine(FlightOption o, Fmt fmt, int usable) {
        List<String> parts = new ArrayList<>();
        int n = o.observationCount() != null ? o.observationCount() : usable;
        if (n > 0) {
            parts.add(n + (n == 1 ? " price seen" : " prices seen"));
        }
        if (o.priceMedian() != null && o.priceMedian().amount() != null && n > 1) {
            parts.add("median " + fmt.money(o.priceMedian()));
        }
        if ("UNKNOWN".equals(o.stopsBasis())) {
            parts.add("stops not stated by the sources");
        }
        return parts.isEmpty() ? null : String.join("; ", parts);
    }

    private static Pick pick(String key, String title, String icon, String id, List<Row> rows, String none) {
        if (id == null) {
            return new Pick(key, title, icon, null, none);
        }
        Row r = rows.stream().filter(x -> id.equals(x.id())).findFirst().orElse(null);
        if (r == null) {
            return new Pick(key, title, icon, null, none);
        }
        List<String> violations = r.option().violatesPrefs();
        if (violations != null && !violations.isEmpty()) {
            return new Pick(key, title, icon, null, "The matching option conflicts with your preferences, so it is not shown as a pick.");
        }
        return new Pick(key, title, icon, r, none);
    }

    private static String researchLine(FlightResearch r) {
        if (r == null) {
            return null;
        }
        StringBuilder sb = new StringBuilder("Checked ");
        sb.append(r.searchesRun() == null ? "an unstated number of" : r.searchesRun()).append(" searches and ")
                .append(r.pagesChecked() == null ? "an unstated number of" : r.pagesChecked()).append(" pages");
        String when = time(r.generatedAt());
        if (when != null) {
            sb.append(" · ").append(when);
        }
        return sb.toString();
    }

    /** ISO instant to "15 Jan 2027 10:00 UTC"; null when unparseable (never echoes raw text). */
    static String time(String iso) {
        if (iso == null || iso.isBlank()) {
            return null;
        }
        try {
            return SEEN.format(OffsetDateTime.parse(iso).withOffsetSameInstant(ZoneOffset.UTC)) + " UTC";
        } catch (DateTimeParseException e) {
            return null;
        }
    }

    private static boolean isGoogle(LinkView v) {
        return v != null && v.domain() != null && (v.domain().equals("google.com") || v.domain().endsWith(".google.com"));
    }

    private static String bare(String host) {
        if (host == null) {
            return "";
        }
        String h = host.toLowerCase(Locale.ROOT);
        return h.startsWith("www.") ? h.substring(4) : h;
    }

    private static Row row(FlightOption o, LinkHelper links, Fmt fmt, List<LinkView> airlines, LinkView sectionGoogle,
                           boolean openJaw) {
        List<Obs> obs = new ArrayList<>();
        if (o.priceObservations() != null) {
            for (PriceObservation po : o.priceObservations()) {
                if (po == null) {
                    continue;
                }
                LinkView lv = po.source() == null ? null : links.source(po.source(), false);
                obs.add(new Obs(fmt.money(po.amount()),
                        po.amountConverted() == null ? null : fmt.money(po.amountConverted()),
                        lv == null ? null : lv.domain(), lv,
                        po.source() == null ? null : time(po.source().accessedAt()),
                        Fmt.humanize(po.extraction()), Fmt.humanize(po.scope()), po.context(),
                        Boolean.TRUE.equals(po.outlier()), "ROUTE_MINIMUM".equals(po.dateEvidence()), obsDetail(po, fmt)));
            }
        }
        List<Obs> usable = obs.stream().filter(x -> !x.outlier()).toList();
        long sources = usable.stream().map(x -> x.domain() == null ? "?" : bare(x.domain())).distinct().count();

        boolean quoted = "QUOTED".equals(o.priceBasis());
        // A7.3: only any-date teaser prices were seen: shown as such, never as a typical price
        boolean teaser = !usable.isEmpty() && usable.stream().allMatch(Obs::routeMinimum);
        Money low = o.priceLow();
        Money high = o.priceHigh();
        boolean hasRange = low != null && low.amount() != null;
        // A8.2: the one figure every surface shows (contract 1.5 priceFigure) is the headline, with its basis
        Money figure = o.priceFigure() != null && o.priceFigure().amount() != null ? o.priceFigure() : null;
        String figureBasis = o.figureBasis();
        boolean hasPrice = figure != null || hasRange || (o.price() != null && o.price().amount() != null);
        String price;
        String range = null;
        if (!hasPrice) {
            price = NONE_PRICE;
        } else if (figure != null) {
            price = fmt.money(figure);
            Money lowEnd = o.figureLow();
            if ("FLOOR".equals(figureBasis) && lowEnd != null && lowEnd.amount() != null && figure.amount() != null
                    && lowEnd.amount().compareTo(figure.amount()) < 0
                    && java.util.Objects.equals(lowEnd.currency(), figure.currency())) {
                // A10.8 / J1: the distance estimate is the upper end; the low end is the lowest round-trip teaser x season
                price = (figure.currency() == null ? "" : figure.currency() + " ") + whole(lowEnd) + " to " + whole(figure);
                range = "Low end: lowest round-trip teaser seen \u00d7 season factor; not a dated fare.";
            }
            // observations stay below; "typical upper" and "max seen" describe observed prices only
            if (range == null && ("OBSERVED".equals(figureBasis) || figureBasis == null) && hasRange && o.priceHigh() != null && o.priceHigh().amount() != null
                    && o.priceHigh().amount().compareTo(low.amount()) > 0) {
                range = "typical upper (75th pct) " + fmt.money(o.priceHigh());
                Money max = o.priceMaxSeen();
                if (max != null && max.amount() != null && max.amount().compareTo(o.priceHigh().amount()) > 0) {
                    range += ", max seen " + fmt.money(max);
                }
            }
        } else if (quoted) {
            price = fmt.money(o.price());
        } else if (hasRange) {
            price = "from " + fmt.money(low);
            if (high != null && high.amount() != null && high.amount().compareTo(low.amount()) > 0) {
                range = "typical upper (75th pct) " + fmt.money(high);
                Money max = o.priceMaxSeen();
                if (max != null && max.amount() != null && max.amount().compareTo(high.amount()) > 0) {
                    range += ", max seen " + fmt.money(max);
                }
            }
        } else {
            price = "from " + fmt.money(o.price());
        }

        String basis;
        String basisClass;
        if (!hasPrice) {
            basis = NONE_PRICE;
            basisClass = "text-bg-secondary";
        } else if ("FLOOR".equals(figureBasis)) {
            basis = "Estimate (distance-based)";
            basisClass = "text-bg-info";
        } else if ("OBSERVED".equals(figureBasis)) {
            basis = "Unverified prices seen online";
            basisClass = "text-bg-warning";
        } else if ("QUOTED".equals(figureBasis) || quoted) {
            basis = "Quoted";
            basisClass = "text-bg-success";
        } else if (teaser) {
            basis = "Any-date teaser price";
            basisClass = "text-bg-warning";
        } else if ("ESTIMATED_RANGE".equals(o.priceBasis()) && sources >= 2) {
            basis = "Range from " + sources + " sources";
            basisClass = "text-bg-info";
        } else {
            basis = "Unverified";
            basisClass = "text-bg-warning";
        }

        String sourceLine = null;
        if (hasPrice && !quoted && "FLOOR".equals(figureBasis)) {
            // the figure is the distance estimate: it was not seen on any site, so no "Seen on" line under it
            List<String> domains = usable.stream().map(Obs::domain).filter(d -> d != null && !d.isBlank())
                    .map(FlightView::bare).distinct().limit(3).toList();
            if (!domains.isEmpty()) {
                sourceLine = "Distance estimate; teaser prices seen on " + String.join(", ", domains);
            }
        } else if (hasPrice && !quoted) {
            Obs first = usable.stream().filter(x -> x.domain() != null).findFirst().orElse(null);
            if (first != null) {
                sourceLine = "Seen on " + first.domain() + (first.time() == null ? "" : ", " + first.time());
            } else {
                sourceLine = "Source not available";
            }
        }

        String stops = o.stops() == null ? STOPS_NOT_STATED : (o.stops() == 0 ? "Non-stop" : o.stops() + (o.stops() == 1 ? " stop" : " stops"));
        if (openJaw && o.stops() != null && o.returnStops() == null) {
            // the return leg (another airport) was not checked: never claim non-stop both ways
            stops = "Outbound " + (o.stops() == 0 ? "non-stop" : o.stops() + (o.stops() == 1 ? " stop" : " stops"))
                    + "; return not checked";
        }
        String dur = o.totalDurationMinutes() == null ? "Duration not stated"
                : (Boolean.TRUE.equals(o.durationIsEstimated()) ? "est. " : "") + fmt.duration(o.totalDurationMinutes());
        String layover = o.longestLayoverMinutes() == null ? (Integer.valueOf(0).equals(o.stops()) ? "none" : "Layover not stated")
                : fmt.duration(o.longestLayoverMinutes());
        String overnight = yesNo(o.overnightLayover());
        String redEye = yesNo(o.redEye());
        String bags = bags(o);

        List<Fact> facts = List.of(
                new Fact("bi-signpost-split", "Stops", stops),
                new Fact("bi-clock", "Duration", dur),
                new Fact("bi-hourglass-split", "Longest layover", layover),
                new Fact("bi-moon-stars", "Overnight layover", overnight),
                new Fact("bi-brightness-alt-high", "Red-eye", redEye),
                new Fact("bi-briefcase", "Bags", bags));

        List<String> reasons = o.reasons() == null ? List.of()
                : o.reasons().stream().filter(r -> r != null && !r.isBlank()).limit(3).toList();

        LinkView airline = airlineFor(o, airlines, obs);
        LinkView google = o.bookingLinks() == null ? null
                : links.all(o.bookingLinks()).stream().filter(FlightView::isGoogle).findFirst().orElse(null);
        if (google == null) {
            google = sectionGoogle;
        }
        List<LinkView> booking = links.all(o.bookingLinks());
        LinkView tableLink = !booking.isEmpty() ? booking.get(0) : google;

        String labels = o.labels() == null || o.labels().isEmpty()
                ? (o.label() == null ? "" : labelText(o.label()))
                : String.join(", ", o.labels().stream().filter(Objects::nonNull).map(FlightView::labelText).toList());

        return new Row(o, o.id(), labels, o.carriers() == null ? "" : String.join(", ", o.carriers().stream().filter(Objects::nonNull).toList()),
                o.viaIata() == null || o.viaIata().isEmpty() ? "" : String.join(", ", o.viaIata().stream().filter(Objects::nonNull).toList()),
                stops, dur, layover, overnight, redEye, bags, price, range, hasPrice, hasPrice && !quoted, basis,
                basisClass, sourceLine, o.comfortScore(),
                o.comfortScore() == null ? "Comfort: " + NOT_SCORED : "Comfort " + o.comfortScore() + "/100",
                o.valueScore() == null ? "Value: " + NOT_SCORED : "Value " + o.valueScore() + "/100", o.valueScore(),
                facts, reasons, obs, airline, google, tableLink, evidenceLine(o, fmt, usable.size()));
    }

    private static String obsDetail(PriceObservation po, Fmt fmt) {
        List<String> d = new ArrayList<>();
        if (po.carriers() != null && !po.carriers().isEmpty()) {
            d.add(String.join(", ", po.carriers().stream().filter(Objects::nonNull).toList()));
        }
        if (po.stops() != null) {
            d.add(po.stops() == 0 ? "non-stop" : po.stops() + (po.stops() == 1 ? " stop" : " stops"));
        }
        if (po.viaIata() != null && !po.viaIata().isEmpty()) {
            d.add("via " + String.join(", ", po.viaIata().stream().filter(Objects::nonNull).toList()));
        }
        if (po.durationMinutes() != null) {
            d.add(fmt.duration(po.durationMinutes()));
        }
        if (po.departTime() != null && po.arriveTime() != null) {
            d.add(po.departTime() + " to " + po.arriveTime() + (Boolean.TRUE.equals(po.arriveNextDay()) ? " (+1 day)" : ""));
        }
        if (po.bags() != null && !po.bags().isBlank()) {
            d.add(po.bags());
        }
        if (po.travelDatesText() != null && !po.travelDatesText().isBlank()) {
            d.add("dates: " + po.travelDatesText());
        }
        if (po.fx() != null && po.fx().rate() != null) {
            d.add("converted at " + po.fx().rate().stripTrailingZeros().toPlainString() + " "
                    + po.fx().from() + " to " + po.fx().to()
                    + (po.fx().asOf() == null ? "" : ", " + po.fx().asOf())
                    + (po.fx().source() == null ? "" : ", " + po.fx().source()));
        }
        return d.isEmpty() ? null : String.join(" \u00b7 ", d);
    }

    /** Whole units with thousands separators, no currency ("342", "1,610"). */
    private static String whole(Money m) {
        java.text.NumberFormat nf = java.text.NumberFormat.getIntegerInstance(java.util.Locale.ENGLISH);
        return nf.format(m.amount().setScale(0, java.math.RoundingMode.HALF_UP));
    }

    private static String labelText(String label) {
        return "OTHER".equals(label) ? "Other carrier" : Fmt.humanize(label);
    }

    public static final String STOPS_NOT_STATED = "Stops not stated in the price source";
    public static final String BAGS_NOT_STATED = "not stated, check the fare rules";
    public static final String NOT_SCORED = "Not scored (missing data)";

    private static String yesNo(Boolean b) {
        return b == null ? "Not stated" : (b ? "Yes" : "No");
    }

    private static String bags(FlightOption o) {
        if (o.checkedBagsIncluded() == null && o.cabinBagIncluded() == null) {
            return BAGS_NOT_STATED;
        }
        String checked = o.checkedBagsIncluded() == null ? "checked bags not stated" : o.checkedBagsIncluded() + " checked";
        String cabin = o.cabinBagIncluded() == null ? "cabin bag not stated" : (o.cabinBagIncluded() ? "cabin bag" : "no cabin bag");
        return checked + ", " + cabin;
    }

    /** Matches an official airline link to an option by segment carrier name or by the host of a price source. */
    private static LinkView airlineFor(FlightOption o, List<LinkView> airlines, List<Obs> obs) {
        if (airlines.isEmpty()) {
            return null;
        }
        Map<String, LinkView> byName = new LinkedHashMap<>();
        for (LinkView a : airlines) {
            byName.putIfAbsent(a.label().toLowerCase(Locale.ROOT), a);
        }
        List<FlightSegment> segs = new ArrayList<>();
        if (o.outbound() != null) {
            segs.addAll(o.outbound());
        }
        if (o.inbound() != null) {
            segs.addAll(o.inbound());
        }
        for (FlightSegment s : segs) {
            if (s != null && s.carrierName() != null && byName.containsKey(s.carrierName().toLowerCase(Locale.ROOT))) {
                return byName.get(s.carrierName().toLowerCase(Locale.ROOT));
            }
        }
        for (Obs ob : obs) {
            if (ob.domain() == null) {
                continue;
            }
            for (LinkView a : airlines) {
                if (bare(a.domain()).equals(bare(ob.domain()))) {
                    return a;
                }
            }
        }
        return null;
    }

}
