package com.travelagent.web.controller;

import static org.hamcrest.Matchers.containsString;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.travelagent.web.AbstractWebTest;
import com.travelagent.web.client.AgentServiceException;
import com.travelagent.web.contract.PlanStatus;
import com.travelagent.web.contract.PlanStatus.AgentProgress;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpSession;

class PlanStatusControllerTest extends AbstractWebTest {

    private static PlanStatus planStatus(UUID id, String status, int pct, AgentProgress... agents) {
        return new PlanStatus(id.toString(), status, pct, null, null, null, false, List.of(agents), null);
    }

    @Test
    void ownerGetsSanitizedStatusJson() throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of("t1", "Jane"));
        when(client.status(id)).thenReturn(planStatus(id,"RUNNING", 45,
                new AgentProgress("VISA", "RUNNING", "Checking official sources", null, null, null),
                new AgentProgress("EVIL", "RUNNING", "<script>alert(1)</script>", null, null, null),
                new AgentProgress("HOTELS", "WEIRD_STATUS", "Some unknown message", null, null, null)));

        mvc.perform(get("/plans/" + id + "/status.json").session(owner).with(remoteAddr("10.40.0.1")))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("RUNNING"))
                .andExpect(jsonPath("$.progress_pct").value(45))
                .andExpect(jsonPath("$.done").value(false))
                .andExpect(jsonPath("$.agents.length()").value(2))
                .andExpect(jsonPath("$.agents[0].name").value("VISA"))
                .andExpect(jsonPath("$.agents[0].label").value("Visa and entry rules"))
                .andExpect(jsonPath("$.agents[0].message").value("Checking official sources"))
                .andExpect(jsonPath("$.agents[1].status").value("PENDING"))
                .andExpect(jsonPath("$.agents[1].message").value("Waiting"));
    }

    @Test
    void finishedJobAsksTheBrowserToRedirect() throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of());
        when(client.status(id)).thenReturn(planStatus(id,"PARTIAL", 100));

        mvc.perform(get("/plans/" + id + "/status.json").session(owner).with(remoteAddr("10.40.0.2")))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.done").value(true))
                .andExpect(jsonPath("$.failed").value(false))
                .andExpect(jsonPath("$.redirect").value("/plans/" + id));
    }

    @Test
    void failedJobIsReportedAsFailed() throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of());
        when(client.status(id)).thenReturn(planStatus(id,"FAILED", 30));

        mvc.perform(get("/plans/" + id + "/status.json").session(owner).with(remoteAddr("10.40.0.3")))
                .andExpect(jsonPath("$.done").value(true))
                .andExpect(jsonPath("$.failed").value(true));
    }

    @Test
    void anotherSessionGets404() throws Exception {
        UUID id = UUID.randomUUID();
        ownerSession(id, Map.of());
        when(client.status(id)).thenReturn(planStatus(id,"RUNNING", 10));

        mvc.perform(get("/plans/" + id + "/status.json").session(strangerSession()).with(remoteAddr("10.40.0.4")))
                .andExpect(status().isNotFound());
        mvc.perform(get("/plans/" + id + "/status").session(strangerSession()).with(remoteAddr("10.40.0.4")))
                .andExpect(status().isNotFound());
    }

    @Test
    void noSessionAndNonUuidGet404() throws Exception {
        UUID id = UUID.randomUUID();
        mvc.perform(get("/plans/" + id + "/status.json").with(remoteAddr("10.40.0.5")))
                .andExpect(status().isNotFound());
        mvc.perform(get("/plans/not-a-uuid/status.json").session(strangerSession()).with(remoteAddr("10.40.0.5")))
                .andExpect(status().isNotFound());
        // Encoded ';' / '%' are rejected by Spring Security's StrictHttpFirewall (400) before reaching MVC.
        mvc.perform(get("/plans/%27%3Bdrop/status").session(strangerSession()).with(remoteAddr("10.40.0.5")))
                .andExpect(status().is4xxClientError());
    }

    @Test
    void expiredJobGets404AndIsForgotten() throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of());
        when(client.status(id)).thenThrow(new AgentServiceException.NotFound());

        mvc.perform(get("/plans/" + id + "/status.json").session(owner).with(remoteAddr("10.40.0.6")))
                .andExpect(status().isNotFound());
        org.junit.jupiter.api.Assertions.assertTrue(registry.findFor(owner, id).isEmpty());
    }

    @Test
    void upstreamTroubleGives503JsonSoThePageKeepsPolling() throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of());
        when(client.status(id)).thenThrow(new AgentServiceException.Unavailable("down", 503));

        mvc.perform(get("/plans/" + id + "/status.json").session(owner).with(remoteAddr("10.40.0.7")))
                .andExpect(status().isServiceUnavailable())
                .andExpect(jsonPath("$.error").value("unavailable"));
    }

    @Test
    void statusPageEmbedsPollingUrls() throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of());
        mvc.perform(get("/plans/" + id + "/status").session(owner).with(remoteAddr("10.40.0.8")))
                .andExpect(status().isOk())
                .andExpect(content().string(containsString("data-poll-url=\"/plans/" + id + "/status.json\"")))
                .andExpect(content().string(containsString("data-result-url=\"/plans/" + id + "\"")));
    }

    @Test
    void awaitingInputExposesQuestionUrlOnly() throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of("t1", "Jane"));
        PlanStatus.Question q = new PlanStatus.Question(UUID.randomUUID().toString(), "DATES_START", null,
                List.of(new PlanStatus.Choice("start", null), new PlanStatus.Choice("middle", null)), "start", null);
        when(client.status(id)).thenReturn(new PlanStatus(id.toString(), "AWAITING_INPUT", 10, null, null, null,
                false, List.of(), null, q));
        mvc.perform(get("/plans/" + id + "/status.json").session(owner).with(remoteAddr("10.40.0.9")))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("AWAITING_INPUT"))
                .andExpect(jsonPath("$.done").value(false))
                .andExpect(jsonPath("$.question_url").value("/plans/" + id + "/question"))
                .andExpect(jsonPath("$.question").doesNotExist());
    }
}
