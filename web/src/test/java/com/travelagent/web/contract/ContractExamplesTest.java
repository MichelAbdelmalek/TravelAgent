package com.travelagent.web.contract;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assumptions.assumeTrue;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.travelagent.web.client.AgentJson;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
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
}
