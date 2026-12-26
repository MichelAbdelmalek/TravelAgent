package com.travelagent.web.contract;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assumptions.assumeTrue;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.travelagent.web.client.AgentJson;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import org.junit.jupiter.api.Test;

/** Strict deserialization (unknown properties fail) to catch drift between the Java records and the contract. */
class ContractExamplesTest {

    private final ObjectMapper strict = AgentJson.strict();

    @Test
    void localFixtureDeserializesStrictlyAndRoundTrips() throws IOException {
        try (var in = getClass().getResourceAsStream("/fixtures/plan-result.json")) {
            PlanResult r = strict.readValue(in, PlanResult.class);
            assertNotNull(r.visa());
            assertEquals("t1", r.visa().perTraveler().get(0).travelerRef());
            PlanResult again = strict.readValue(strict.writeValueAsBytes(r), PlanResult.class);
            assertEquals(r, again);
        }
    }

    @Test
    void linkAcceptsABareUrlString() throws IOException {
        Link l = strict.readValue("\"https://example.org/\"", Link.class);
        assertEquals("https://example.org/", l.url());
    }

    @Test
    void sharedContractExamplesWhenPresent() throws IOException {
        Path dir = Path.of("..", "contracts", "examples");
        assumeTrue(Files.isDirectory(dir), "contracts/examples not available");
        check(dir.resolve("plan-request.json"), PlanRequest.class);
        check(dir.resolve("plan-accepted.json"), PlanAccepted.class);
        check(dir.resolve("plan-status.json"), PlanStatus.class);
        check(dir.resolve("plan-result.json"), PlanResult.class);
        check(dir.resolve("plan-result-malicious.json"), PlanResult.class);
        check(dir.resolve("plan_result_1_4.json"), PlanResult.class);
        check(dir.resolve("plan_result_1_5.json"), PlanResult.class);
        check(dir.resolve("plan_result_1_6.json"), PlanResult.class);
        check(dir.resolve("plan_result_1_7.json"), PlanResult.class);
        check(dir.resolve("plan_result_1_8.json"), PlanResult.class);
        check(dir.resolve("plan_request_1_9.json"), PlanRequest.class);
        check(dir.resolve("plan_result_1_9.json"), PlanResult.class);
    }

    @Test
    void contractOneElevenExamplesDeserializeStrictly() throws IOException {
        Path req = Path.of("..", "contracts", "examples", "plan_request_1_11.json");
        Path res = Path.of("..", "contracts", "examples", "plan_result_1_11.json");
        assumeTrue(Files.isRegularFile(req) && Files.isRegularFile(res), "contracts/examples not available");
        PlanRequest r = strict.readValue(req.toFile(), PlanRequest.class);
        assertEquals("Cairo", r.residence().city());
        PlanResult p = strict.readValue(res.toFile(), PlanResult.class);
        assertEquals("1.11", p.contractVersion());
        assertEquals(2, p.visa().application().facts().size());
        assertEquals("SERVICE_FEE", p.visa().application().facts().get(1).kind());
        assertEquals(java.util.List.of("LEAD_TIME", "BIOMETRICS"), p.visa().application().unknownFacts());
        assertEquals("ROBOTS_DISALLOWED", p.visa().entryResearch().get(0).reason());
        assertEquals("https://www.netherlandsworldwide.nl/", p.visa().entryResearch().get(0).startLink().url());
        check(req, PlanRequest.class);
        check(res, PlanResult.class);
        // a 1.10 payload (no 1.11 fields) still reads under the strict mapper
        PlanResult old = strict.readValue(Path.of("..", "contracts", "examples", "plan_result_1_10.json").toFile(), PlanResult.class);
        assertEquals("1.10", old.contractVersion());
        assertTrue(old.visa().application().facts().isEmpty());
    }

    @Test
    void contractOneTenExamplesDeserializeStrictly() throws IOException {
        Path st = Path.of("..", "contracts", "examples", "plan-status-awaiting.json");
        Path res = Path.of("..", "contracts", "examples", "plan_result_1_10.json");
        assumeTrue(Files.isRegularFile(st) && Files.isRegularFile(res), "contracts/examples not available");
        PlanStatus s = strict.readValue(st.toFile(), PlanStatus.class);
        assertEquals("AWAITING_INPUT", s.status());
        assertEquals("DATES_START", s.question().code());
        assertEquals(3, s.question().choices().size());
        assertEquals("1.10", strict.readValue(res.toFile(), PlanResult.class).contractVersion());
        check(st, PlanStatus.class);
    }

    @Test
    void contractOneNineExamplesDeserializeStrictly() throws IOException {
        Path req = Path.of("..", "contracts", "examples", "plan_request_1_9.json");
        Path res = Path.of("..", "contracts", "examples", "plan_result_1_9.json");
        assumeTrue(Files.isRegularFile(req) && Files.isRegularFile(res), "contracts/examples not available");
        PlanRequest r = strict.readValue(req.toFile(), PlanRequest.class);
        assertEquals(Boolean.TRUE, r.preferences().accommodation().arranged());
        assertEquals(java.util.List.of("2027-10-24", "2027-10-29"), r.dates().skipDates());
        assertEquals(r, strict.readValue(strict.writeValueAsBytes(r), PlanRequest.class));
        PlanResult out = strict.readValue(res.toFile(), PlanResult.class);
        assertEquals("1.9", out.contractVersion());
        assertNotNull(out.hotels().cityStays().get(0).coverageNote());
        assertEquals("FREE_TIME", out.itinerary().days().get(out.itinerary().days().size() - 1).items().get(0).itemKind());
        assertEquals(out, strict.readValue(strict.writeValueAsBytes(out), PlanResult.class));
    }

    @Test
    void contractOneFourExampleDeserializesStrictly() throws IOException {
        Path file = Path.of("..", "contracts", "examples", "plan_result_1_4.json");
        assumeTrue(Files.isRegularFile(file), "contracts/examples not available");
        PlanResult r = strict.readValue(file.toFile(), PlanResult.class);
        assertEquals("1.4", r.contractVersion());
        assertEquals(1, r.visa().provenanceSummary().researchedOfficial());
        assertEquals("FOUND_OFFICIAL", r.visa().entryResearch().get(0).outcome());
        var rest = r.dining().restaurants().get(0);
        assertEquals("VERIFIED", rest.verification().status());
        assertEquals("VEGAN", rest.menu().dishes().get(0).fits().get(0));
        assertEquals("LUNCH", r.itinerary().days().get(0).meals().get(0).slot());
        assertEquals("NOT_CHECKED", rest.verification().osmLink().checkStatus());
        PlanResult again = strict.readValue(strict.writeValueAsBytes(r), PlanResult.class);
        assertEquals(r, again);
    }

    @Test
    void contractOneSixExampleDeserializesStrictly() throws IOException {
        Path file = Path.of("..", "contracts", "examples", "plan_result_1_6.json");
        assumeTrue(Files.isRegularFile(file), "contracts/examples not available");
        PlanResult r = strict.readValue(file.toFile(), PlanResult.class);
        assertEquals("1.6", r.contractVersion());
        var o = r.flights().options().get(0);
        assertEquals("FLOOR", o.figureBasis());
        assertEquals("OTHER", o.label());
        assertEquals("TRANSFER", r.itinerary().days().get(0).items().get(0).itemKind());
        assertEquals("INTERCITY", r.budget().lines().get(0).lineKind());
        assertNotNull(r.hotels().cityStays().get(0).coverageNote());
        PlanResult again = strict.readValue(strict.writeValueAsBytes(r), PlanResult.class);
        assertEquals(r, again);
    }

    @Test
    void contractOneEightExampleDeserializesStrictly() throws IOException {
        Path file = Path.of("..", "contracts", "examples", "plan_result_1_8.json");
        assumeTrue(Files.isRegularFile(file), "contracts/examples not available");
        PlanResult r = strict.readValue(file.toFile(), PlanResult.class);
        assertEquals("1.8", r.contractVersion());
        assertEquals("NO_MATCH", r.visa().entryResearch().get(0).reason());
        assertNotNull(r.flights().options().get(0).figureLow());
        var items = r.itinerary().days().get(1).items();
        var ev = items.get(items.size() - 1);
        assertEquals("EVENT", ev.itemKind());
        assertNotNull(ev.eventSource());
        PlanResult again = strict.readValue(strict.writeValueAsBytes(r), PlanResult.class);
        assertEquals(r, again);
    }

    @Test
    void contractOneSevenExampleDeserializesStrictly() throws IOException {
        Path file = Path.of("..", "contracts", "examples", "plan_result_1_7.json");
        assumeTrue(Files.isRegularFile(file), "contracts/examples not available");
        PlanResult r = strict.readValue(file.toFile(), PlanResult.class);
        assertEquals("1.7", r.contractVersion());
        assertEquals("DISTRICT", r.itinerary().days().get(0).items().get(0).verification().status());
        assertEquals(Boolean.TRUE, r.budget().intercityAtRisk());
        assertEquals("Deutschlandticket", r.essentials().transitPass().name());
        var lean = r.budget().leanPlan().days().get(0).items();
        var last = lean.get(lean.size() - 1);
        assertEquals(Boolean.TRUE, last.neutral());
        assertEquals(Boolean.TRUE, last.notPriced());
        PlanResult again = strict.readValue(strict.writeValueAsBytes(r), PlanResult.class);
        assertEquals(r, again);
    }

    @Test
    void contractOneFiveExampleDeserializesStrictly() throws IOException {
        Path file = Path.of("..", "contracts", "examples", "plan_result_1_5.json");
        assumeTrue(Files.isRegularFile(file), "contracts/examples not available");
        PlanResult r = strict.readValue(file.toFile(), PlanResult.class);
        assertEquals("1.5", r.contractVersion());
        var b = r.budget();
        assertEquals("OVER", b.status());
        assertEquals("BUDGET", b.costTier());
        assertEquals("BUDGET_LEVEL", b.tierReason());
        assertEquals(184, b.shareOfBudgetPct());
        assertNotNull(b.leanPlan());
        assertEquals(b.leanPlan().totalInScope(), b.minimumEstimate());
        assertEquals("HOSTEL_BED", b.leanPlan().tradeOffs().get(0).code());
        assertEquals("OFFICIAL_PAGE", r.visa().application().channelOrigin());
        assertEquals("ROUTE_MINIMUM", r.flights().options().get(0).priceObservations().get(2).dateEvidence());
        assertNotNull(r.visa().fundsCheck().dailyRule());
        PlanResult again = strict.readValue(strict.writeValueAsBytes(r), PlanResult.class);
        assertEquals(r, again);
    }

    @Test
    void flightContractOneOneFieldsDeserialize() throws IOException {
        try (var in = getClass().getResourceAsStream("/fixtures/plan-result-flights.json")) {
            PlanResult r = strict.readValue(in, PlanResult.class);
            var f = r.flights();
            assertEquals("f2", f.picks().cheapestId());
            assertEquals("f1", f.picks().bestValueId());
            assertEquals(4, f.research().searchesRun());
            assertEquals(5250, f.routeFacts().distanceKm());
            var o = f.options().get(0);
            assertEquals("ESTIMATED_RANGE", o.priceBasis());
            assertEquals(2, o.priceObservations().size());
            assertEquals(84, o.valueScore());
            assertEquals(1, f.airlineLinks().size());
        }
    }

    @Test
    void unknownFutureFlightFieldsAreTolerated() throws IOException {
        var mapper = AgentJson.lenient();
        var root = (com.fasterxml.jackson.databind.node.ObjectNode) mapper
                .readTree(getClass().getResourceAsStream("/fixtures/plan-result-flights.json"));
        ((com.fasterxml.jackson.databind.node.ObjectNode) root.get("flights")).put("future_field", "x");
        ((com.fasterxml.jackson.databind.node.ObjectNode) root.get("flights").get("options").get(0)).put("future", 1);
        assertNotNull(mapper.treeToValue(root, PlanResult.class).flights());
    }

    @Test
    void visaContractOneThreeFieldsDeserializeAndOlderPayloadsGetSafeDefaults() throws IOException {
        Path file = Path.of("..", "contracts", "examples", "plan-result.json");
        assumeTrue(Files.exists(file), "contracts/examples not available");
        PlanResult r = strict.readValue(Files.readAllBytes(file), PlanResult.class);
        var v = r.visa();
        assertEquals("1.3", r.contractVersion());
        assertEquals(4, v.timeline().size());
        assertEquals("CONSULAR_VISA", v.perTraveler().get(0).checklistKind());
        assertEquals("DATASET", v.perTraveler().get(1).byNationality().get(0).fact().origin());
        assertEquals(2, v.application().candidates().size());
        assertEquals("PROVIDER_SEE_LINK", v.fees().get(1).amountKind());
        assertNotNull(v.fundsCheck());

        // 1.2-style visa section: every new field absent -> null-safe defaults
        var old = strict.readValue(
                "{\"destination_country\":\"FR\",\"per_traveler\":[{\"traveler_ref\":\"t1\"}],"
                        + "\"documents\":[{\"name\":\"Passport\"}],\"application\":{},\"steps\":[{\"order\":1}]}",
                PlanResult.VisaSection.class);
        assertEquals(0, old.timeline().size());
        assertEquals(0, old.tips().size());
        assertEquals(0, old.extraOfficialItems().size());
        assertEquals("UNKNOWN", old.perTraveler().get(0).checklistKind());
        assertEquals(0, old.perTraveler().get(0).byNationality().size());
        assertEquals("OTHER", old.documents().get(0).group());
        assertEquals(0, old.documents().get(0).prepareTips().size());
        assertEquals(0, old.application().candidates().size());
        assertEquals("OTHER", old.steps().get(0).kind());
    }

    private <T> void check(Path file, Class<T> type) throws IOException {
        if (!Files.exists(file)) {
            return;
        }
        T value = strict.readValue(Files.readAllBytes(file), type);
        assertEquals(value, strict.readValue(strict.writeValueAsBytes(value), type), file.toString());
    }

    @Test
    void contractOneTwelveExampleDeserializesStrictly() throws IOException {
        Path res = Path.of("..", "contracts", "examples", "plan_result_1_12.json");
        assumeTrue(Files.isRegularFile(res), "contracts/examples not available");
        PlanResult p = strict.readValue(res.toFile(), PlanResult.class);
        assertEquals("1.12", p.contractVersion());
        var o = p.flights().options().get(0);
        assertEquals("STATED", o.stopsBasis());
        assertEquals(Integer.valueOf(0), o.priceObservations().get(0).stops());
        assertEquals("ECB via Frankfurter", o.priceObservations().get(0).fx().source());
        assertEquals("NONSTOP_STATED", p.flights().routeInfo().get(0).kind());
        assertEquals("CHQ", p.flights().airportComparison().get(0).iata());
        assertEquals("ROBOTS_DISALLOW", p.flights().research().skipped().get(0).reason());
        PlanResult old = strict.readValue(Path.of("..", "contracts", "examples", "plan_result_1_11.json").toFile(), PlanResult.class);
        assertEquals("1.11", old.contractVersion());
    }

    @Test
    void contractOneSixteenExampleDeserializesStrictly() throws IOException {
        Path res = Path.of("..", "contracts", "examples", "plan_result_1_16.json");
        assumeTrue(Files.isRegularFile(res), "contracts/examples not available");
        PlanResult p = strict.readValue(res.toFile(), PlanResult.class);
        assertEquals("1.16", p.contractVersion());
        var hint = p.overview().warnings().stream().filter(w -> "FLIGHT_MONTH_HINT".equals(w.code())).findFirst().orElseThrow();
        assertEquals("INFO", hint.severity());
        check(res, PlanResult.class);
    }

    @Test
    void plan_result_1_17_parses_fare_picks() throws IOException {
        Path res = Path.of("..", "contracts", "examples", "plan_result_1_17.json");
        assumeTrue(Files.isRegularFile(res), "contracts/examples not available");
        PlanResult p = strict.readValue(res.toFile(), PlanResult.class);
        assertEquals("1.17", p.contractVersion());
        assertEquals(3, p.flights().farePicks().size());
        assertEquals(List.of("BEST_BALANCE", "NON_STOP"), p.flights().farePicks().get(0).labels());
        assertEquals("BEY", p.flights().farePicks().get(0).outbound().fromIata());
        check(res, PlanResult.class);
    }

    @Test
    void plan_result_1_23_parses_google_places() throws IOException {
        Path res = Path.of("..", "contracts", "examples", "plan_result_1_23.json");
        assumeTrue(Files.isRegularFile(res), "contracts/examples not available");
        PlanResult p = strict.readValue(res.toFile(), PlanResult.class);
        assertEquals("1.23", p.contractVersion());
        assertEquals(2, p.hotels().cityStays().get(0).googleHotels().size());
        assertEquals("Summarized with Gemini",
                p.hotels().cityStays().get(0).googleHotels().get(0).google().reviewSummary().disclosure());
        assertEquals("Google Maps", p.placesToVisit().attribution());
        assertTrue(!p.placesToVisit().cities().get(0).gems().isEmpty());
        assertEquals(2, p.dining().restaurants().stream().filter(r -> r.google() != null).count());
        check(res, PlanResult.class);
    }

    @Test
    void plan_result_1_22_has_no_places_to_visit() throws IOException {
        Path res = Path.of("..", "contracts", "examples", "plan_result_1_22.json");
        assumeTrue(Files.isRegularFile(res), "contracts/examples not available");
        PlanResult p = strict.readValue(res.toFile(), PlanResult.class);
        assertNull(p.placesToVisit());
    }

    @Test
    void plan_result_1_22_parses() throws IOException {
        Path res = Path.of("..", "contracts", "examples", "plan_result_1_22.json");
        assumeTrue(Files.isRegularFile(res), "contracts/examples not available");
        PlanResult p = strict.readValue(res.toFile(), PlanResult.class);
        assertEquals("1.22", p.contractVersion());
        assertEquals(1, p.overview().warnings().stream()
                .filter(w -> "FLIGHT_FARES_FLEX_BASIS".equals(w.code())).count());
        check(res, PlanResult.class);
    }

    @Test
    void plan_result_1_21_parses_replan_fields() throws IOException {
        Path res = Path.of("..", "contracts", "examples", "plan_result_1_21.json");
        assumeTrue(Files.isRegularFile(res), "contracts/examples not available");
        PlanResult p = strict.readValue(res.toFile(), PlanResult.class);
        assertEquals("1.21", p.contractVersion());
        assertEquals("fp_4", p.flights().chosenFlightId());
        assertNotNull(p.basedOnJobId());
        check(res, PlanResult.class);
    }

    @Test
    void plan_result_1_20_parses_dates_differ() throws IOException {
        Path res = Path.of("..", "contracts", "examples", "plan_result_1_20.json");
        assumeTrue(Files.isRegularFile(res), "contracts/examples not available");
        PlanResult p = strict.readValue(res.toFile(), PlanResult.class);
        assertEquals("1.20", p.contractVersion());
        List<PlanResult.FlightChoice> choices = p.flights().flightChoices();
        assertEquals(Boolean.FALSE, choices.get(0).datesDiffer());
        assertEquals(Boolean.TRUE, choices.get(1).datesDiffer());
        assertNull(p.flights().chosenFlightId());
        assertNull(p.basedOnJobId());
        check(res, PlanResult.class);
    }

    @Test
    void plan_result_1_19_has_null_dates_differ() throws IOException {
        Path res = Path.of("..", "contracts", "examples", "plan_result_1_19.json");
        assumeTrue(Files.isRegularFile(res), "contracts/examples not available");
        PlanResult p = strict.readValue(res.toFile(), PlanResult.class);
        assertNull(p.flights().flightChoices().get(0).datesDiffer());
    }

    @Test
    void plan_result_1_19_parses_flight_choices() throws IOException {
        Path res = Path.of("..", "contracts", "examples", "plan_result_1_19.json");
        assumeTrue(Files.isRegularFile(res), "contracts/examples not available");
        PlanResult p = strict.readValue(res.toFile(), PlanResult.class);
        assertEquals("1.19", p.contractVersion());
        assertEquals(2, p.flights().flightChoices().size());
        assertEquals("BEY", p.flights().flightChoices().get(0).airportIata());
        assertEquals(List.of("CHEAPEST", "FEWEST_STOPS"), p.flights().flightChoices().get(0).rankReasons());
        assertEquals("BUDGET_CUT_SHORT", p.flights().flightNotice().code());
        check(res, PlanResult.class);
    }

    @Test
    void plan_result_1_17_has_no_flight_choices() throws IOException {
        Path res = Path.of("..", "contracts", "examples", "plan_result_1_17.json");
        assumeTrue(Files.isRegularFile(res), "contracts/examples not available");
        PlanResult p = strict.readValue(res.toFile(), PlanResult.class);
        assertTrue(p.flights().flightChoices() == null || p.flights().flightChoices().isEmpty());
        assertNull(p.flights().flightNotice());
    }

    @Test
    void plan_result_1_16_has_no_fare_picks() throws IOException {
        Path res = Path.of("..", "contracts", "examples", "plan_result_1_16.json");
        assumeTrue(Files.isRegularFile(res), "contracts/examples not available");
        PlanResult p = strict.readValue(res.toFile(), PlanResult.class);
        assertTrue(p.flights().farePicks() == null || p.flights().farePicks().isEmpty());
    }

    @Test
    void fare_book_link_example_parses() throws IOException {
        Path file = Path.of("..", "contracts", "examples", "fare-book-link.json");
        assumeTrue(Files.isRegularFile(file), "contracts/examples not available");
        FareBookLink l = strict.readValue(file.toFile(), FareBookLink.class);
        assertTrue(l.url().startsWith("https://links.duffel.com/"));
        assertTrue(l.expiresAt() != null);
    }

    @Test
    void pasteEntryResultExampleParsesStrictly() throws IOException {
        Path file = Path.of("..", "contracts", "examples", "paste-entry-result.json");
        assumeTrue(Files.isRegularFile(file), "contracts/examples not available");
        PasteEntryResult r = strict.readValue(file.toFile(), PasteEntryResult.class);
        assertEquals("APPLIED", r.status());
        assertEquals("VISA_REQUIRED", r.entry());
        assertEquals(90, r.maxStayDays());
        assertTrue(r.missing().isEmpty());
    }

    @Test
    void factRefWithoutViaPasteStillParses() throws IOException {
        PlanResult.FactRef f = strict.readValue("{\"origin\":\"CURATED\"}", PlanResult.FactRef.class);
        assertEquals("CURATED", f.origin());
        assertEquals(null, f.viaPaste());
        PlanResult.FactRef p = strict.readValue("{\"origin\":\"RESEARCHED\",\"via_paste\":true}", PlanResult.FactRef.class);
        assertEquals(Boolean.TRUE, p.viaPaste());
    }

    @Test
    void pasteEntryRequestKeepsTextAndUrlOutOfToString() {
        PasteEntryRequest q = new PasteEntryRequest("LB", "https://www.auswaertiges-amt.de/secret", "secret text");
        assertTrue(!q.toString().contains("secret"));
    }

    @Test
    void awaitingDatesExampleParses() throws IOException {
        Path st = Path.of("..", "contracts", "examples", "plan-status-awaiting-dates.json");
        assumeTrue(Files.isRegularFile(st), "contracts/examples not available");
        PlanStatus s = strict.readValue(st.toFile(), PlanStatus.class);
        assertEquals("DATES_FLIGHT", s.question().code());
        assertEquals(5, s.question().datesChecked());
        assertNotNull(s.question().choices().get(0).price());
        check(st, PlanStatus.class);
    }
}
