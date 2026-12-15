package com.travelagent.web.controller;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.travelagent.web.AbstractWebTest;
import com.travelagent.web.client.AgentServiceException;
import com.travelagent.web.contract.FareBookLink;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.mock.web.MockHttpSession;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;

/** The Duffel book endpoint (contract 1.18): CSRF, ownership, pick id, host allowlist, headers, no open redirect. */
class FareBookControllerTest extends AbstractWebTest {

    private UUID id;
    private MockHttpSession owner;
    private int ipCounter = 1;

    private void setUpPlan() {
        id = UUID.randomUUID();
        owner = ownerSession(id, Map.of("t1", "Jane Traveler"));
        when(client.result(id)).thenReturn(Optional.of(fixture("plan-result-v14.json")));
    }

    private MockHttpServletRequestBuilder book(String pickId) {
        return post("/plans/" + id + "/fares/" + pickId + "/book").session(owner).with(remoteAddr("10.80.0." + ipCounter++)).with(csrf());
    }

    @Test
    void post_without_csrf_is_403() throws Exception {
        setUpPlan();
        mvc.perform(post("/plans/" + id + "/fares/fp_1/book").session(owner).with(remoteAddr("10.80.1.1")))
                .andExpect(status().isForbidden());
        verify(client, never()).fareBookLink(any(), anyString());
    }

    @Test
    void other_session_is_404() throws Exception {
        setUpPlan();
        mvc.perform(post("/plans/" + id + "/fares/fp_1/book").session(strangerSession()).with(remoteAddr("10.80.1.2")).with(csrf()))
                .andExpect(status().isNotFound());
        verify(client, never()).fareBookLink(any(), anyString());
    }

    @Test
    void bad_pick_id_is_400() throws Exception {
        setUpPlan();
        for (String bad : List.of("fp_9", "fp_0", "x", "FP_1", "fp_12")) {
            mvc.perform(book(bad)).andExpect(status().isBadRequest());
        }
        verify(client, never()).fareBookLink(any(), anyString());
    }

    @Test
    void book_redirects_303_to_allowlisted_host() throws Exception {
        setUpPlan();
        when(client.fareBookLink(eq(id), eq("fp_1"))).thenReturn(new FareBookLink("https://links.duffel.com/s/abc", null));
        mvc.perform(book("fp_1")).andExpect(status().isSeeOther())
                .andExpect(header().string("Location", "https://links.duffel.com/s/abc"))
                .andExpect(header().string("Cache-Control", org.hamcrest.Matchers.containsString("no-store")))
                .andExpect(header().string("Referrer-Policy", "no-referrer"));
    }

    @Test
    void host_match_is_case_insensitive() throws Exception {
        setUpPlan();
        when(client.fareBookLink(eq(id), eq("fp_2"))).thenReturn(new FareBookLink("https://LINKS.Duffel.com/s/abc", null));
        mvc.perform(book("fp_2")).andExpect(status().isSeeOther());
    }

    @Test
    void book_redirect_refuses_other_host() throws Exception {
        setUpPlan();
        for (String u : List.of("https://evil.example/s", "http://links.duffel.com/s", "https://links.duffel.com:8443/s",
                "https://a@links.duffel.com/s", "javascript:alert(1)", "//evil.example", "https://links.duffel.com.evil.example/s",
                "https://evil.example\\@links.duffel.com/s", "https://links.duffel.com/s x", "", "  ")) {
            when(client.fareBookLink(eq(id), eq("fp_1"))).thenReturn(new FareBookLink(u, null));
            MockHttpServletResponse res = mvc.perform(book("fp_1")).andExpect(status().isOk()).andReturn().getResponse();
            assertNull(res.getHeader("Location"), "no Location for " + u);
            assertTrue(res.getContentAsString().contains("Booking through Duffel is not available right now"), u);
            assertTrue(res.getHeader("Cache-Control").contains("no-store"));
            assertTrue("no-referrer".equals(res.getHeader("Referrer-Policy")));
        }
    }

    @Test
    void null_link_is_unavailable() throws Exception {
        setUpPlan();
        when(client.fareBookLink(eq(id), eq("fp_1"))).thenReturn(new FareBookLink(null, null));
        MockHttpServletResponse res = mvc.perform(book("fp_1")).andExpect(status().isOk()).andReturn().getResponse();
        assertNull(res.getHeader("Location"));
    }

    @Test
    void agent_unavailable_shows_notice_without_location() throws Exception {
        setUpPlan();
        when(client.fareBookLink(eq(id), eq("fp_1"))).thenThrow(new AgentServiceException.Unavailable("busy", 503));
        MockHttpServletResponse res = mvc.perform(book("fp_1")).andExpect(status().isOk()).andReturn().getResponse();
        assertNull(res.getHeader("Location"));
        assertTrue(res.getContentAsString().contains("Booking through Duffel is not available right now"));
    }

    @Test
    void expired_offer_shows_notice() throws Exception {
        setUpPlan();
        when(client.fareBookLink(eq(id), eq("fp_1"))).thenThrow(new AgentServiceException.Conflict());
        String html = mvc.perform(book("fp_1")).andExpect(status().isOk()).andReturn().getResponse().getContentAsString();
        assertTrue(html.contains("The price changed or the offer is gone"));
        assertFalse(html.contains("not available right now"));
    }

    @Test
    void agent_rate_limit_is_429_page() throws Exception {
        setUpPlan();
        when(client.fareBookLink(eq(id), eq("fp_1"))).thenThrow(new AgentServiceException.RateLimited());
        mvc.perform(book("fp_1")).andExpect(status().isTooManyRequests())
                .andExpect(header().string("Cache-Control", org.hamcrest.Matchers.containsString("no-store")));
    }

    @Test
    void agent_not_found_is_404() throws Exception {
        setUpPlan();
        when(client.fareBookLink(eq(id), eq("fp_1"))).thenThrow(new AgentServiceException.NotFound());
        mvc.perform(book("fp_1")).andExpect(status().isNotFound());
    }
}
