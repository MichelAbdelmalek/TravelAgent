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

    private <T> void check(Path file, Class<T> type) throws IOException {
        if (!Files.exists(file)) {
            return;
        }
        T value = strict.readValue(Files.readAllBytes(file), type);
        assertEquals(value, strict.readValue(strict.writeValueAsBytes(value), type), file.toString());
    }
}
