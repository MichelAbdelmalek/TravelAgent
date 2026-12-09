package com.travelagent.web.controller;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.atLeast;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.travelagent.web.AbstractWebTest;
import com.travelagent.web.contract.PasteEntryRequest;
import com.travelagent.web.contract.PasteEntryResult;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.mock.web.MockHttpSession;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;

/** The entry-rule paste form (contract 1.14): CSRF, party-only passports, the cap, the cache eviction and the banners. */
class PlanPasteEntryControllerTest extends AbstractWebTest {

    private static final String URL = "https://www.diplomatie.gouv.fr/en/entering-france";

    private UUID id;
    private MockHttpSession owner;

    private void setUpPlan() {
        id = UUID.randomUUID();
        owner = ownerSession(id, Map.of("t1", "Jane Traveler"));
        when(client.result(id)).thenReturn(Optional.of(fixture("plan-result-v14.json"))); // party LB, CA, EG; t2 is UNKNOWN
    }

    private MockHttpServletRequestBuilder paste(String nationality, String text, String ip) {
        return post("/plans/" + id + "/paste/entry").session(owner).with(remoteAddr(ip)).with(csrf())
                .param("nationality", nationality).param("sourceUrl", URL).param("text", text);
    }

    private static PasteEntryResult applied() {
        return new PasteEntryResult("APPLIED", null, List.of(), "VISA_REQUIRED", 90, "Citizens need a visa.", "www.diplomatie.gouv.fr",
                "NO_ROW");
    }

    @Test
    void withoutCsrfIsForbiddenAndNothingIsSent() throws Exception {
        setUpPlan();
        mvc.perform(post("/plans/" + id + "/paste/entry").session(owner).with(remoteAddr("10.70.0.1"))
                        .param("nationality", "LB").param("sourceUrl", URL).param("text", "x"))
                .andExpect(status().isForbidden());
        verify(client, never()).pasteEntry(any(), any());
    }

    @Test
    void aPassportNobodyHoldsIsBadRequest() throws Exception {
        setUpPlan();
        mvc.perform(paste("FR", "x", "10.70.0.2")).andExpect(status().isBadRequest());
        verify(client, never()).pasteEntry(any(), any());
    }

    @Test
    void overLongOrBlankTextIsBadRequestBeforeAnyAgentCall() throws Exception {
        setUpPlan();
        mvc.perform(paste("LB", "x".repeat(20_001), "10.70.0.3")).andExpect(status().isBadRequest());
        mvc.perform(paste("LB", "   ", "10.70.0.3")).andExpect(status().isBadRequest());
        verify(client, never()).pasteEntry(any(), any());
    }

    @Test
    void appliedShowsTheBannerSendsLfAndEvictsTheCachedResult() throws Exception {
        setUpPlan();
        when(client.pasteEntry(eq(id), any())).thenReturn(applied());
        String html = mvc.perform(paste("lb", "Line one\r\nLine two", "10.70.0.4")).andExpect(status().isOk())
                .andReturn().getResponse().getContentAsString();
        ArgumentCaptor<PasteEntryRequest> sent = ArgumentCaptor.forClass(PasteEntryRequest.class);
        verify(client).pasteEntry(eq(id), sent.capture());
        assertTrue("LB".equals(sent.getValue().nationality()), "nationality is upper-cased");
        assertFalse(sent.getValue().text().contains("\r"), "CRLF is sent as LF");
        verify(client, atLeast(2)).result(id); // the cached result was dropped and the plan loaded again
        assertTrue(html.contains("Used for this plan only"));
        assertTrue(html.contains("We cannot check that the text comes from the page you opened"));
        assertTrue(html.contains("Confirmed information of ours is not replaced"));
    }

    @Test
    void aKeptConfirmedRowIsNotReportedAsUsed() throws Exception {
        setUpPlan();
        when(client.pasteEntry(eq(id), any())).thenReturn(new PasteEntryResult("APPLIED", null, List.of(), "VISA_FREE", 90, "q",
                "www.diplomatie.gouv.fr", "CONFIRMED_ROW_KEPT"));
        String html = mvc.perform(paste("EG", "text", "10.70.0.7")).andExpect(status().isOk()).andReturn().getResponse().getContentAsString();
        assertTrue(html.contains("Not used: our confirmed information for this passport was kept"));
        assertFalse(html.contains("Used for this plan only"));
    }

    @Test
    void aFailedReloadAfterAnAppliedPasteStillShowsThePlanAndTheBanner() throws Exception {
        setUpPlan();
        when(client.pasteEntry(eq(id), any())).thenReturn(applied());
        when(client.result(id)).thenReturn(Optional.of(fixture("plan-result-v14.json")))
                .thenThrow(new com.travelagent.web.client.AgentServiceException.Unavailable("busy", 503));
        String html = mvc.perform(paste("EG", "text", "10.70.0.9")).andExpect(status().isOk()).andReturn().getResponse().getContentAsString();
        assertTrue(html.contains("Used for this plan only"));
    }

    @Test
    void thePasteRequestNeverPrintsItsContent() {
        String s = new PasteEntryRequest("EG", URL, "secret text").toString();
        assertFalse(s.contains("EG") || s.contains("secret") || s.contains("diplomatie"));
    }

    @Test
    void theFormReturnsToTheVisaTab() throws Exception {
        setUpPlan();
        when(client.pasteEntry(eq(id), any())).thenReturn(applied());
        String html = mvc.perform(paste("EG", "text", "10.70.0.8")).andReturn().getResponse().getContentAsString();
        assertTrue(html.contains("/paste/entry#tab-visa"), "plan.js only restores #tab-... hashes");
    }

    @Test
    void needsMoreAndRejectedShowFixedSentences() throws Exception {
        setUpPlan();
        when(client.pasteEntry(eq(id), any())).thenReturn(
                new PasteEntryResult("NEEDS_MORE", "r", List.of("RULE_NOT_CLEAR"), null, null, null, "www.diplomatie.gouv.fr", null));
        String more = mvc.perform(paste("EG", "text", "10.70.0.5")).andExpect(status().isOk()).andReturn().getResponse().getContentAsString();
        assertTrue(more.contains("does not say clearly whether a visa is needed"));
        assertFalse(more.contains("Used for this plan only"));
        when(client.pasteEntry(eq(id), any())).thenReturn(
                new PasteEntryResult("REJECTED", "The link is not an official government page for this destination.", List.of(), null,
                        null, null, null, null));
        String rej = mvc.perform(paste("EG", "text", "10.70.0.6")).andExpect(status().isOk()).andReturn().getResponse().getContentAsString();
        assertTrue(rej.contains("not an official government page for this destination"));
    }
}
