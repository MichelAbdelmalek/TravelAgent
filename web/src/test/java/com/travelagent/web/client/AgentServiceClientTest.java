package com.travelagent.web.client;

import static com.github.tomakehurst.wiremock.client.WireMock.aResponse;
import static com.github.tomakehurst.wiremock.client.WireMock.equalTo;
import static com.github.tomakehurst.wiremock.client.WireMock.get;
import static com.github.tomakehurst.wiremock.client.WireMock.getRequestedFor;
import static com.github.tomakehurst.wiremock.client.WireMock.post;
import static com.github.tomakehurst.wiremock.client.WireMock.postRequestedFor;
import static com.github.tomakehurst.wiremock.client.WireMock.urlEqualTo;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.github.tomakehurst.wiremock.WireMockServer;
import com.github.tomakehurst.wiremock.core.WireMockConfiguration;
import com.github.tomakehurst.wiremock.stubbing.Scenario;
import com.github.tomakehurst.wiremock.verification.LoggedRequest;
import com.travelagent.web.TestForms;
import com.travelagent.web.config.AgentClientConfig;
import com.travelagent.web.config.AppProperties;
import com.travelagent.web.contract.PlanAccepted;
import com.travelagent.web.contract.PlanStatus;
import com.travelagent.web.mapping.TripFormMapper;
import java.nio.charset.StandardCharsets;
import java.time.Clock;
import java.time.Duration;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

class AgentServiceClientTest {

    private static final String SECRET = "wiremock-secret-wiremock-secret-0123456789";
    private static WireMockServer wm;
    private AgentServiceClient client;
    private HmacSigner signer;

    @BeforeAll
    static void start() {
        wm = new WireMockServer(WireMockConfiguration.options().dynamicPort());
        wm.start();
    }

    @AfterAll
    static void stop() {
        wm.stop();
    }

    @BeforeEach
    void setUp() {
        wm.resetAll();
        client = clientWithReadTimeout(Duration.ofSeconds(3));
    }

    private AgentServiceClient clientWithReadTimeout(Duration read) {
        AppProperties props = new AppProperties(
                new AppProperties.Agent("http://localhost:" + wm.port(), "k1", SECRET, Duration.ofSeconds(1), read),
                new AppProperties.RateLimit(5, 120, 10), false, Duration.ofMinutes(5),
                new AppProperties.Auth(false, "", ""),
                new AppProperties.Links(List.of(), List.of(), List.of()),
                new AppProperties.Fares(List.of("links.duffel.com"), false));
        AgentClientConfig cfg = new AgentClientConfig();
        signer = cfg.hmacSigner(props, Clock.systemUTC());
        return cfg.agentServiceClient(cfg.agentRestClient(props, signer));
    }

    @Test
    void submitSendsSignedSnakeCaseBody() throws Exception {
        UUID id = UUID.randomUUID();
        wm.stubFor(post(urlEqualTo("/v1/plans")).willReturn(aResponse().withStatus(202)
                .withHeader("Content-Type", "application/json")
                .withBody("{\"job_id\":\"" + id + "\",\"status\":\"QUEUED\",\"created_at\":\"2026-11-30T10:15:00Z\"}")));

        PlanAccepted accepted = client.submit(new TripFormMapper().map(TestForms.valid(), TestForms.today()).request());
        assertEquals(id.toString(), accepted.jobId());

        List<LoggedRequest> reqs = wm.findAll(postRequestedFor(urlEqualTo("/v1/plans"))
                .withHeader("X-TA-Key-Id", equalTo("k1")));
        assertEquals(1, reqs.size());
        LoggedRequest r = reqs.get(0);
        String body = new String(r.getBody(), StandardCharsets.UTF_8);
        assertTrue(body.contains("\"trip_purpose\""), body);
        assertTrue(body.contains("\"age_at_departure\""), body);
        assertFalse(body.contains("tripPurpose"), body);
        assertFalse(body.contains("Jane"), body);

        String ts = r.getHeader("X-TA-Timestamp");
        String nonce = r.getHeader("X-TA-Nonce");
        String expected = signer.signature(HmacSigner.canonical("POST", "/v1/plans", ts, nonce, r.getBody()));
        assertEquals(expected, r.getHeader("X-TA-Signature"));
    }

    @Test
    void replan_posts_empty_body_and_maps_codes() {
        UUID id = UUID.randomUUID();
        UUID next = UUID.randomUUID();
        wm.stubFor(post(urlEqualTo("/v1/plans/" + id + "/picks/fp_4/replan")).willReturn(aResponse().withStatus(202)
                .withHeader("Content-Type", "application/json")
                .withBody("{\"job_id\":\"" + next + "\",\"status\":\"QUEUED\",\"created_at\":\"2026-12-19T10:00:00Z\"}")));
        assertEquals(next.toString(), client.replanFromPick(id, "fp_4").jobId());
        LoggedRequest r = wm.findAll(postRequestedFor(urlEqualTo("/v1/plans/" + id + "/picks/fp_4/replan"))).get(0);
        assertEquals("{}", new String(r.getBody(), StandardCharsets.UTF_8));
        assertEquals(signer.signature(HmacSigner.canonical("POST", "/v1/plans/" + id + "/picks/fp_4/replan",
                r.getHeader("X-TA-Timestamp"), r.getHeader("X-TA-Nonce"), r.getBody())), r.getHeader("X-TA-Signature"));

        wm.stubFor(post(urlEqualTo("/v1/plans/" + id + "/picks/fp_5/replan")).willReturn(aResponse().withStatus(404)
                .withHeader("Content-Type", "application/json").withBody("{\"error\":{\"code\":\"NOT_FOUND\",\"message\":\"x\"}}")));
        org.junit.jupiter.api.Assertions.assertThrows(AgentServiceException.NotFound.class, () -> client.replanFromPick(id, "fp_5"));
        wm.stubFor(post(urlEqualTo("/v1/plans/" + id + "/picks/fp_6/replan")).willReturn(aResponse().withStatus(429)
                .withHeader("Content-Type", "application/json").withBody("{\"error\":{\"code\":\"RATE_LIMITED\",\"message\":\"x\"}}")));
        org.junit.jupiter.api.Assertions.assertThrows(AgentServiceException.RateLimited.class, () -> client.replanFromPick(id, "fp_6"));
        assertEquals(1, wm.findAll(postRequestedFor(urlEqualTo("/v1/plans/" + id + "/picks/fp_6/replan"))).size());
    }

    @Test
    void getRequestsAreSignedOverPathWithEmptyBody() {
        UUID id = UUID.randomUUID();
        wm.stubFor(get(urlEqualTo("/v1/plans/" + id)).willReturn(aResponse().withStatus(200)
                .withHeader("Content-Type", "application/json")
                .withBody("{\"job_id\":\"" + id + "\",\"status\":\"RUNNING\",\"progress_pct\":45,\"result_available\":false,"
                        + "\"agents\":[{\"name\":\"VISA\",\"status\":\"RUNNING\",\"message\":\"m\"}],\"error\":null}")));

        PlanStatus s = client.status(id);
        assertEquals("RUNNING", s.status());
        assertEquals(45, s.progressPct());
        assertEquals("VISA", s.agents().get(0).name());

        LoggedRequest r = wm.findAll(getRequestedFor(urlEqualTo("/v1/plans/" + id))).get(0);
        String expected = signer.signature(HmacSigner.canonical("GET", "/v1/plans/" + id,
                r.getHeader("X-TA-Timestamp"), r.getHeader("X-TA-Nonce"), new byte[0]));
        assertEquals(expected, r.getHeader("X-TA-Signature"));
    }

    @Test
    void resultNotReadyYieldsEmpty() {
        UUID id = UUID.randomUUID();
        wm.stubFor(get(urlEqualTo("/v1/plans/" + id + "/result")).willReturn(aResponse().withStatus(409)
                .withBody("{\"error\":{\"code\":\"NOT_READY\",\"message\":\"x\"}}")));
        assertTrue(client.result(id).isEmpty());
    }

    @Test
    void notFoundThrows() {
        UUID id = UUID.randomUUID();
        wm.stubFor(get(urlEqualTo("/v1/plans/" + id)).willReturn(aResponse().withStatus(404)));
        assertThrows(AgentServiceException.NotFound.class, () -> client.status(id));
    }

    @Test
    void validationErrorCarriesDetailsOnly() {
        wm.stubFor(post(urlEqualTo("/v1/plans")).willReturn(aResponse().withStatus(400)
                .withBody("{\"error\":{\"code\":\"VALIDATION_ERROR\",\"message\":\"bad\",\"details\":"
                        + "[{\"field\":\"travelers[0].passport_expiry\",\"issue\":\"must be after trip end date\"}]}}")));
        AgentServiceException.Validation e = assertThrows(AgentServiceException.Validation.class,
                () -> client.submit(new TripFormMapper().map(TestForms.valid(), TestForms.today()).request()));
        assertEquals("travelers[0].passport_expiry", e.details().get(0).field());
    }

    @Test
    void busyStatusesMapToUnavailableAndPostIsNotRetried() {
        wm.stubFor(post(urlEqualTo("/v1/plans")).willReturn(aResponse().withStatus(503)));
        assertThrows(AgentServiceException.Unavailable.class,
                () -> client.submit(new TripFormMapper().map(TestForms.valid(), TestForms.today()).request()));
        assertEquals(1, wm.findAll(postRequestedFor(urlEqualTo("/v1/plans"))).size());
    }

    @Test
    void getIsRetriedOn503() {
        UUID id = UUID.randomUUID();
        String path = "/v1/plans/" + id;
        wm.stubFor(get(urlEqualTo(path)).inScenario("retry").whenScenarioStateIs(Scenario.STARTED)
                .willReturn(aResponse().withStatus(503)).willSetStateTo("second"));
        wm.stubFor(get(urlEqualTo(path)).inScenario("retry").whenScenarioStateIs("second")
                .willReturn(aResponse().withStatus(200).withHeader("Content-Type", "application/json")
                        .withBody("{\"job_id\":\"" + id + "\",\"status\":\"RUNNING\"}")));
        assertEquals("RUNNING", client.status(id).status());
        assertEquals(2, wm.findAll(getRequestedFor(urlEqualTo(path))).size());
    }

    @Test
    void readTimeoutBecomesUnavailable() {
        UUID id = UUID.randomUUID();
        wm.stubFor(get(urlEqualTo("/v1/plans/" + id)).willReturn(aResponse().withStatus(200).withFixedDelay(2500)));
        AgentServiceClient slow = clientWithReadTimeout(Duration.ofMillis(400));
        assertThrows(AgentServiceException.Unavailable.class, () -> slow.status(id));
    }

    @Test
    void capabilitiesNeverThrow() {
        wm.stubFor(get(urlEqualTo("/v1/capabilities")).willReturn(aResponse().withStatus(500)));
        assertFalse(client.capabilities().amadeusEnabled());
    }

    @Test
    void answerIsNeverRetriedAndMaps409ToConflict() {
        UUID id = UUID.randomUUID();
        wm.stubFor(post(urlEqualTo("/v1/plans/" + id + "/answer")).willReturn(aResponse().withStatus(409)
                .withHeader("Content-Type", "application/json")
                .withBody("{\"error\":{\"code\":\"NOT_AWAITING_INPUT\",\"message\":\"No question is waiting\"}}")));
        assertThrows(AgentServiceException.Conflict.class,
                () -> client.answer(id, new com.travelagent.web.contract.PlanAnswer(UUID.randomUUID().toString(), "middle")));
        assertEquals(1, wm.findAll(postRequestedFor(urlEqualTo("/v1/plans/" + id + "/answer"))).size());
    }

    @Test
    void answerSendsSnakeCaseBody() throws Exception {
        UUID id = UUID.randomUUID();
        UUID q = UUID.randomUUID();
        wm.stubFor(post(urlEqualTo("/v1/plans/" + id + "/answer")).willReturn(aResponse().withStatus(202)
                .withHeader("Content-Type", "application/json")
                .withBody("{\"job_id\":\"" + id + "\",\"status\":\"RUNNING\",\"progress_pct\":10,\"agents\":[],"
                        + "\"result_available\":false}")));
        PlanStatus st = client.answer(id, new com.travelagent.web.contract.PlanAnswer(q.toString(), "middle"));
        assertEquals("RUNNING", st.status());
        LoggedRequest sent = wm.findAll(postRequestedFor(urlEqualTo("/v1/plans/" + id + "/answer"))).get(0);
        String body = sent.getBodyAsString();
        assertTrue(body.contains("\"question_id\":\"" + q + "\"") && body.contains("\"choice_id\":\"middle\""), body);
    }

    @Test
    void pasteVisaSendsSnakeCaseNeverRetriesAndParsesTheResult() {
        wm.stubFor(post(urlEqualTo("/v1/paste/visa")).willReturn(aResponse().withStatus(200)
                .withHeader("Content-Type", "application/json")
                .withBody("{\"status\":\"OK\",\"channel\":\"VFS_GLOBAL\",\"providers\":[\"VFS_GLOBAL\"],\"quote\":\"q\","
                        + "\"source_host\":\"www.netherlandsworldwide.nl\",\"residence_matched\":true,\"comparison\":\"MATCHES\"}")));
        var res = client.pasteVisa(new com.travelagent.web.contract.PasteVisaRequest("EG", "NL", "https://x.nl/a", "hello"));
        assertEquals("OK", res.status());
        assertEquals("MATCHES", res.comparison());
        assertTrue(res.residenceMatched());
        LoggedRequest sent = wm.findAll(postRequestedFor(urlEqualTo("/v1/paste/visa"))).get(0);
        String body = sent.getBodyAsString();
        assertTrue(body.contains("\"source_url\":\"https://x.nl/a\"") && body.contains("\"text\":\"hello\""), body);
    }

    @Test
    void pasteVisaIsNeverRetriedOn503() {
        wm.stubFor(post(urlEqualTo("/v1/paste/visa")).willReturn(aResponse().withStatus(503)));
        assertThrows(AgentServiceException.Unavailable.class,
                () -> client.pasteVisa(new com.travelagent.web.contract.PasteVisaRequest("EG", "NL", "https://x.nl/a", "hello")));
        assertEquals(1, wm.findAll(postRequestedFor(urlEqualTo("/v1/paste/visa"))).size());
    }

    private String bookPath(UUID id) {
        return "/v1/plans/" + id + "/fares/fp_2/book-link";
    }

    @Test
    void fareBookLinkPostsSignedEmptyBodyAndParses() {
        UUID id = UUID.randomUUID();
        wm.stubFor(post(urlEqualTo(bookPath(id))).willReturn(aResponse().withStatus(200)
                .withHeader("Content-Type", "application/json")
                .withBody("{\"url\":\"https://links.duffel.com/s/abc\",\"expires_at\":\"2026-12-15T10:00:00Z\"}")));
        com.travelagent.web.contract.FareBookLink link = client.fareBookLink(id, "fp_2");
        assertEquals("https://links.duffel.com/s/abc", link.url());
        assertEquals("2026-12-15T10:00:00Z", link.expiresAt());
        LoggedRequest r = wm.findAll(postRequestedFor(urlEqualTo(bookPath(id)))).get(0);
        assertEquals("{}", new String(r.getBody(), StandardCharsets.UTF_8));
        String expected = signer.signature(HmacSigner.canonical("POST", bookPath(id), r.getHeader("X-TA-Timestamp"),
                r.getHeader("X-TA-Nonce"), r.getBody()));
        assertEquals(expected, r.getHeader("X-TA-Signature"));
    }

    @Test
    void fareBookLink409IsConflictAnd429IsRateLimitedAndNeverRetried() {
        UUID id = UUID.randomUUID();
        wm.stubFor(post(urlEqualTo(bookPath(id))).willReturn(aResponse().withStatus(409)));
        assertThrows(AgentServiceException.Conflict.class, () -> client.fareBookLink(id, "fp_2"));
        wm.stubFor(post(urlEqualTo(bookPath(id))).willReturn(aResponse().withStatus(429)));
        assertThrows(AgentServiceException.RateLimited.class, () -> client.fareBookLink(id, "fp_2"));
        assertEquals(2, wm.findAll(postRequestedFor(urlEqualTo(bookPath(id)))).size());
    }

    @Test
    void fareBookLink503And404UseTheSharedErrorMapping() {
        UUID id = UUID.randomUUID();
        wm.stubFor(post(urlEqualTo(bookPath(id))).willReturn(aResponse().withStatus(503)));
        assertThrows(AgentServiceException.Unavailable.class, () -> client.fareBookLink(id, "fp_2"));
        wm.stubFor(post(urlEqualTo(bookPath(id))).willReturn(aResponse().withStatus(404)));
        assertThrows(AgentServiceException.NotFound.class, () -> client.fareBookLink(id, "fp_2"));
    }
}
