package com.travelagent.web.controller;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.travelagent.web.AbstractWebTest;
import com.travelagent.web.client.AgentServiceException;
import com.travelagent.web.contract.PlanAccepted;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpSession;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;

/** Re-plan from a flight choice (contract 1.21): CSRF, ownership, pick id, name map copied in the registry only. */
@TestPropertySource(properties = "app.fares.replan-enabled=true")
class FlightReplanControllerTest extends AbstractWebTest {

    private static int ipCounter = 1;
    private UUID id;
    private MockHttpSession owner;

    private void setUpPlan() {
        id = UUID.randomUUID();
        owner = ownerSession(id, Map.of("t1", "Jane Traveler"));
        when(client.result(id)).thenReturn(Optional.of(fixture("plan-result-v14.json")));
    }

    private static String ip() {
        return "10.90." + (ipCounter / 250) + "." + (ipCounter++ % 250 + 1);
    }

    private MockHttpServletRequestBuilder replan(String pickId) {
        return post("/plans/" + id + "/picks/" + pickId + "/replan").session(owner).with(remoteAddr(ip())).with(csrf());
    }

    private static PlanAccepted accepted(UUID n) {
        return new PlanAccepted(n.toString(), "QUEUED", "2026-12-19T10:00:00Z", null);
    }

    @Test
    void post_without_csrf_is_403() throws Exception {
        setUpPlan();
        mvc.perform(post("/plans/" + id + "/picks/fp_4/replan").session(owner).with(remoteAddr(ip())))
                .andExpect(status().isForbidden());
        verify(client, never()).replanFromPick(any(), anyString());
    }

    @Test
    void other_session_is_404() throws Exception {
        setUpPlan();
        mvc.perform(post("/plans/" + id + "/picks/fp_4/replan").session(strangerSession()).with(remoteAddr(ip())).with(csrf()))
                .andExpect(status().isNotFound());
        verify(client, never()).replanFromPick(any(), anyString());
    }

    @Test
    void bad_pick_id_is_400() throws Exception {
        setUpPlan();
        for (String bad : List.of("fp_0", "fp_100", "x")) {
            mvc.perform(replan(bad)).andExpect(status().isBadRequest());
        }
        verify(client, never()).replanFromPick(any(), anyString());
    }

    @Test
    void accepted_registers_names_and_redirects() throws Exception {
        setUpPlan();
        UUID next = UUID.randomUUID();
        when(client.replanFromPick(eq(id), eq("fp_4"))).thenReturn(accepted(next));
        mvc.perform(replan("fp_4")).andExpect(status().isSeeOther())
                .andExpect(header().string("Location", "/plans/" + next + "/status"))
                .andExpect(header().string("Cache-Control", org.hamcrest.Matchers.containsString("no-store")));
        String token = (String) owner.getAttribute(com.travelagent.web.session.JobOwnershipRegistry.OWNER_ATTR);
        var created = registry.find(token, next);
        assertTrue(created.isPresent());
        assertEquals(Map.of("t1", "Jane Traveler"), created.get().refToName());
        assertTrue(registry.find(token, id).isPresent());
    }

    @Test
    void agent_404_shows_no_longer_available() throws Exception {
        setUpPlan();
        when(client.replanFromPick(eq(id), anyString())).thenThrow(new AgentServiceException.NotFound());
        mvc.perform(replan("fp_4")).andExpect(status().isNotFound())
                .andExpect(content().string(org.hamcrest.Matchers.containsString("This plan is no longer available.")));
    }

    @Test
    void agent_429_is_429() throws Exception {
        setUpPlan();
        when(client.replanFromPick(eq(id), anyString())).thenThrow(new AgentServiceException.RateLimited());
        mvc.perform(replan("fp_4")).andExpect(status().isTooManyRequests())
                .andExpect(content().string(org.hamcrest.Matchers.containsString("Please wait a little and try again.")));
    }

    @Test
    void agent_conflict_or_busy_is_503_page() throws Exception {
        setUpPlan();
        when(client.replanFromPick(eq(id), eq("fp_4"))).thenThrow(new AgentServiceException.Conflict());
        when(client.replanFromPick(eq(id), eq("fp_5"))).thenThrow(new AgentServiceException.Unavailable("busy", 503));
        for (String p : List.of("fp_4", "fp_5")) {
            mvc.perform(replan(p)).andExpect(status().isServiceUnavailable())
                    .andExpect(content().string(org.hamcrest.Matchers.containsString(
                            "The planning service is busy right now. Please try again in a few minutes.")));
        }
    }

    @Test
    void delete_one_plan_leaves_the_other() throws Exception {
        setUpPlan();
        UUID next = UUID.randomUUID();
        when(client.replanFromPick(eq(id), eq("fp_4"))).thenReturn(accepted(next));
        when(client.result(next)).thenReturn(Optional.of(fixture("plan-result-v14.json")));
        mvc.perform(replan("fp_4")).andExpect(status().isSeeOther());
        mvc.perform(post("/plans/" + id + "/delete").session(owner).with(remoteAddr(ip())).with(csrf()))
                .andExpect(status().is3xxRedirection());
        String token = (String) owner.getAttribute(com.travelagent.web.session.JobOwnershipRegistry.OWNER_ATTR);
        assertTrue(registry.find(token, next).isPresent());
        assertTrue(registry.find(token, id).isEmpty());
        mvc.perform(get("/plans/" + next).session(owner).with(remoteAddr(ip()))).andExpect(status().isOk());
    }
}
