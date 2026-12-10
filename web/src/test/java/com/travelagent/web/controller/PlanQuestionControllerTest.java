package com.travelagent.web.controller;

import static org.hamcrest.Matchers.containsString;
import static org.hamcrest.Matchers.not;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.redirectedUrl;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.travelagent.web.AbstractWebTest;
import com.travelagent.web.client.AgentServiceException;
import com.travelagent.web.contract.PlanAnswer;
import com.travelagent.web.contract.Money;
import com.travelagent.web.contract.PlanStatus;
import java.math.BigDecimal;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpSession;

class PlanQuestionControllerTest extends AbstractWebTest {

    private static PlanStatus awaiting(UUID id, String qid, String code, String ref, PlanStatus.Choice... c) {
        PlanStatus.Question q = new PlanStatus.Question(qid, code, ref, List.of(c), c[c.length - 1].id(), null);
        return new PlanStatus(id.toString(), "AWAITING_INPUT", 10, null, null, null, false, List.of(), null, q);
    }

    private static PlanStatus running(UUID id) {
        return new PlanStatus(id.toString(), "RUNNING", 10, null, null, null, false, List.of(), null);
    }

    @Test
    void getRedirectsWhenNotAwaiting() throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of());
        when(client.status(id)).thenReturn(running(id));
        mvc.perform(get("/plans/" + id + "/question").session(owner).with(remoteAddr("10.60.0.1")))
                .andExpect(status().is3xxRedirection()).andExpect(redirectedUrl("/plans/" + id + "/status"));
    }

    @Test
    void getUnknownCodeRedirects() throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of());
        when(client.status(id)).thenReturn(awaiting(id, UUID.randomUUID().toString(), "EVIL",
                null, new PlanStatus.Choice("a", null), new PlanStatus.Choice("b", null)));
        mvc.perform(get("/plans/" + id + "/question").session(owner).with(remoteAddr("10.60.0.2")))
                .andExpect(status().is3xxRedirection());
    }

    @Test
    void getRendersChoicesWithTravellerNameFromSession() throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of("t1", "Jane"));
        when(client.status(id)).thenReturn(awaiting(id, UUID.randomUUID().toString(), "PASSPORT_CHOICE", "t1",
                new PlanStatus.Choice("nat_1", "LB"), new PlanStatus.Choice("nat_2", "CA"),
                new PlanStatus.Choice("best", null)));
        mvc.perform(get("/plans/" + id + "/question").session(owner).with(remoteAddr("10.60.0.3")))
                .andExpect(status().isOk())
                .andExpect(content().string(containsString("Which passport will Jane travel on?")))
                .andExpect(content().string(containsString("Canada passport")))
                .andExpect(content().string(containsString("name=\"_csrf\"")));
    }

    @Test
    void postWithoutCsrfIsForbidden() throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of());
        mvc.perform(post("/plans/" + id + "/question").session(owner).with(remoteAddr("10.60.0.4"))
                        .param("questionId", UUID.randomUUID().toString()).param("choiceId", "start"))
                .andExpect(status().isForbidden());
        verify(client, never()).answer(any(), any());
    }

    @Test
    void postChoiceNotOfferedIsRejectedWithoutAgentCall() throws Exception {
        UUID id = UUID.randomUUID();
        String qid = UUID.randomUUID().toString();
        MockHttpSession owner = ownerSession(id, Map.of());
        when(client.status(id)).thenReturn(awaiting(id, qid, "DATES_START", null,
                new PlanStatus.Choice("start", null), new PlanStatus.Choice("end", null)));
        mvc.perform(post("/plans/" + id + "/question").session(owner).with(csrf()).with(remoteAddr("10.60.0.5"))
                        .param("questionId", qid).param("choiceId", "middle"))
                .andExpect(status().is3xxRedirection());
        mvc.perform(post("/plans/" + id + "/question").session(owner).with(csrf()).with(remoteAddr("10.60.0.5"))
                        .param("questionId", qid).param("choiceId", "bad id!"))
                .andExpect(status().is3xxRedirection());
        verify(client, never()).answer(any(), any());
    }

    @Test
    void postValidCallsAgentOnceAndRedirectsToStatus() throws Exception {
        UUID id = UUID.randomUUID();
        String qid = UUID.randomUUID().toString();
        MockHttpSession owner = ownerSession(id, Map.of());
        when(client.status(id)).thenReturn(awaiting(id, qid, "DATES_START", null,
                new PlanStatus.Choice("start", null), new PlanStatus.Choice("middle", null)));
        when(client.answer(any(), any())).thenReturn(running(id));
        mvc.perform(post("/plans/" + id + "/question").session(owner).with(csrf()).with(remoteAddr("10.60.0.6"))
                        .param("questionId", qid).param("choiceId", "middle"))
                .andExpect(status().is3xxRedirection()).andExpect(redirectedUrl("/plans/" + id + "/status"));
        verify(client, times(1)).answer(id, new PlanAnswer(qid, "middle"));
    }

    @Test
    void postConflictRedirectsWithFlash() throws Exception {
        UUID id = UUID.randomUUID();
        String qid = UUID.randomUUID().toString();
        MockHttpSession owner = ownerSession(id, Map.of());
        when(client.status(id)).thenReturn(awaiting(id, qid, "DATES_START", null,
                new PlanStatus.Choice("start", null), new PlanStatus.Choice("middle", null)));
        when(client.answer(any(), any())).thenThrow(new AgentServiceException.Conflict());
        mvc.perform(post("/plans/" + id + "/question").session(owner).with(csrf()).with(remoteAddr("10.60.0.7"))
                        .param("questionId", qid).param("choiceId", "start"))
                .andExpect(status().is3xxRedirection()).andExpect(redirectedUrl("/plans/" + id + "/status"));
    }

    private static PlanStatus datesStatus(UUID id, String qid, String start, List<String> carriers, Integer stops) {
        PlanStatus.Choice c = new PlanStatus.Choice("d_20270307", null, start, "2027-03-17",
                new Money(new BigDecimal("412"), "USD"), "OBSERVED", stops, carriers, List.of("CHEAPEST"));
        PlanStatus.Question q = new PlanStatus.Question(qid, "DATES_FLIGHT", null, List.of(c), "d_20270307", null,
                5, 3);
        return new PlanStatus(id.toString(), "AWAITING_INPUT", 10, null, null, null, false, List.of(), null, q);
    }

    @Test
    void getRendersDateOptionsFromBundle() throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of());
        when(client.status(id)).thenReturn(datesStatus(id, UUID.randomUUID().toString(), "2027-03-07",
                List.of("LH"), null));
        mvc.perform(get("/plans/" + id + "/question").session(owner).with(remoteAddr("10.60.0.20")))
                .andExpect(status().isOk())
                .andExpect(content().string(containsString("stops not stated")))
                .andExpect(content().string(containsString("We checked 5 dates")))
                .andExpect(content().string(containsString("7 Mar 2027")))
                .andExpect(content().string(containsString("unverified")));
    }

    @Test
    void getEscapesCarrierValues() throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of());
        when(client.status(id)).thenReturn(datesStatus(id, UUID.randomUUID().toString(), "2027-03-07",
                List.of("<s>"), 1));
        mvc.perform(get("/plans/" + id + "/question").session(owner).with(remoteAddr("10.60.0.21")))
                .andExpect(status().isOk())
                .andExpect(content().string(not(containsString("<s>"))));
    }

    @Test
    void getRedirectsWhenDateChoiceMissesDates() throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of());
        when(client.status(id)).thenReturn(datesStatus(id, UUID.randomUUID().toString(), null, List.of("LH"), 1));
        mvc.perform(get("/plans/" + id + "/question").session(owner).with(remoteAddr("10.60.0.22")))
                .andExpect(redirectedUrl("/plans/" + id + "/status"));
    }

    @Test
    void postDatesWithoutCsrfIsForbidden() throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of());
        mvc.perform(post("/plans/" + id + "/question").session(owner).with(remoteAddr("10.60.0.23"))
                        .param("questionId", UUID.randomUUID().toString()).param("choiceId", "d_20270307"))
                .andExpect(status().isForbidden());
    }

    @Test
    void postDateNotOfferedIsRejectedWithoutAgentCall() throws Exception {
        UUID id = UUID.randomUUID();
        String qid = UUID.randomUUID().toString();
        MockHttpSession owner = ownerSession(id, Map.of());
        when(client.status(id)).thenReturn(datesStatus(id, qid, "2027-03-07", List.of("LH"), 1));
        mvc.perform(post("/plans/" + id + "/question").session(owner).with(csrf()).with(remoteAddr("10.60.0.24"))
                        .param("questionId", qid).param("choiceId", "d_20990101"))
                .andExpect(status().is3xxRedirection());
        verify(client, never()).answer(any(), any());
    }
}
