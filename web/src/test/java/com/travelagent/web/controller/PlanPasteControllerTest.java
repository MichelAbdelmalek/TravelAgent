package com.travelagent.web.controller;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.travelagent.web.AbstractWebTest;
import com.travelagent.web.contract.PasteVisaRequest;
import com.travelagent.web.contract.PasteVisaResult;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.mock.web.MockHttpSession;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;

/** The visa paste form (contract 1.13): CSRF, the pair comes from the loaded plan, the cap, and an escaped, link-free card. */
class PlanPasteControllerTest extends AbstractWebTest {

    private static final String URL = "https://www.netherlandsworldwide.nl/visa-the-netherlands/schengen-visa/apply-egypt";
    private static final Pattern ANCHOR = Pattern.compile("<a\\s[^>]*href=\"[^\"]*\"[^>]*>", Pattern.CASE_INSENSITIVE);

    private UUID id;
    private MockHttpSession owner;

    private void setUpPlan() {
        id = UUID.randomUUID();
        owner = ownerSession(id, Map.of("t1", "Jane Traveler"));
        when(client.result(id)).thenReturn(Optional.of(fixture("plan-result.json"))); // AE -> FR
    }

    private MockHttpServletRequestBuilder paste(String residence, String destination, String text, String ip) {
        return post("/plans/" + id + "/paste/visa").session(owner).with(remoteAddr(ip)).with(csrf())
                .param("residence", residence).param("destination", destination)
                .param("sourceUrl", URL).param("text", text);
    }

    private static PasteVisaResult ok(String quote) {
        return new PasteVisaResult("OK", null, "VFS_GLOBAL", List.of("VFS_GLOBAL"), quote, "www.netherlandsworldwide.nl",
                true, "NO_REVIEWED_ROW");
    }

    @Test
    void withoutCsrfIsForbiddenAndNothingIsSent() throws Exception {
        setUpPlan();
        mvc.perform(post("/plans/" + id + "/paste/visa").session(owner).with(remoteAddr("10.60.0.1"))
                        .param("residence", "AE").param("destination", "FR").param("sourceUrl", URL).param("text", "x"))
                .andExpect(status().isForbidden());
        verify(client, never()).pasteVisa(any());
    }

    @Test
    void aPairNotInThePlanIsBadRequest() throws Exception {
        setUpPlan();
        mvc.perform(paste("EG", "NL", "x", "10.60.0.2")).andExpect(status().isBadRequest());
        verify(client, never()).pasteVisa(any());
    }

    @Test
    void textOverTheCapIsBadRequestBeforeAnyAgentCall() throws Exception {
        setUpPlan();
        mvc.perform(paste("AE", "FR", "x".repeat(20_001), "10.60.0.3")).andExpect(status().isBadRequest());
        mvc.perform(paste("AE", "FR", "   ", "10.60.0.3")).andExpect(status().isBadRequest());
        verify(client, never()).pasteVisa(any());
    }

    @Test
    void someoneElsesPlanIsNotFound() throws Exception {
        setUpPlan();
        mvc.perform(post("/plans/" + id + "/paste/visa").session(strangerSession()).with(remoteAddr("10.60.0.4")).with(csrf())
                        .param("residence", "AE").param("destination", "FR").param("sourceUrl", URL).param("text", "x"))
                .andExpect(status().isNotFound());
    }

    @Test
    void validPostShowsTheUnverifiedCardWithHostAndQuoteAsPlainText() throws Exception {
        setUpPlan();
        String quote = "Go to the VFS Global centre <script>alert(1)</script> https://evil.example/x";
        when(client.pasteVisa(any())).thenReturn(ok(quote));
        String before = mvc.perform(get("/plans/" + id).session(owner).with(remoteAddr("10.60.0.5")))
                .andReturn().getResponse().getContentAsString();
        String html = mvc.perform(paste("AE", "FR", "Go to the VFS Global centre", "10.60.0.5"))
                .andExpect(status().isOk()).andReturn().getResponse().getContentAsString();

        ArgumentCaptor<PasteVisaRequest> sent = ArgumentCaptor.forClass(PasteVisaRequest.class);
        verify(client).pasteVisa(sent.capture());
        assertTrue("AE".equals(sent.getValue().residence()) && "FR".equals(sent.getValue().destination()));

        assertTrue(html.contains("From your paste, not verified"));
        assertTrue(html.contains("www.netherlandsworldwide.nl"));
        assertTrue(html.contains("we cannot check that this text comes from that page"));
        assertTrue(html.contains("Go to the VFS Global centre &lt;script&gt;alert(1)&lt;/script&gt;"), "quote is escaped text");
        assertFalse(html.contains("<script>alert(1)"));
        assertFalse(html.contains("href=\"https://evil.example"), "no link comes from pasted content");
        assertFalse(html.contains("href=\"" + URL), "the pasted source URL is never turned into a link");
        // the card adds no anchor at all
        assertTrue(anchors(html) == anchors(before), "the paste result must not add any link to the page");
    }

    @Test
    void rejectedResultShowsTheReason() throws Exception {
        setUpPlan();
        when(client.pasteVisa(any())).thenReturn(new PasteVisaResult("REJECTED", "The source address is not an official government page we know",
                null, List.of(), null, null, false, null));
        String html = mvc.perform(paste("AE", "FR", "text", "10.60.0.6")).andExpect(status().isOk())
                .andReturn().getResponse().getContentAsString();
        assertTrue(html.contains("not an official government page we know"));
        assertFalse(html.contains("From your paste, not verified"));
    }

    private static int anchors(String html) {
        Matcher m = ANCHOR.matcher(html);
        int n = 0;
        while (m.find()) {
            n++;
        }
        return n;
    }

    @Test
    void windowsLineBreaksDoNotPushANearCapPasteOverTheCap() throws Exception {
        setUpPlan();
        when(client.pasteVisa(any())).thenReturn(ok("q"));
        String text = ("x".repeat(99) + "\r\n").repeat(190); // 19,000 characters as typed; 19,190 as a browser submits it
        text += "y".repeat(1_000); // 20,000 once CRLF counts as one character, 20,190 as submitted
        mvc.perform(paste("AE", "FR", text, "10.60.0.7")).andExpect(status().isOk());
        ArgumentCaptor<PasteVisaRequest> sent = ArgumentCaptor.forClass(PasteVisaRequest.class);
        verify(client).pasteVisa(sent.capture());
        assertFalse(sent.getValue().text().contains("\r"), "CRLF is sent as LF");
        assertTrue(sent.getValue().text().length() <= 20_000);
    }

    @Test
    void comparisonWordingDoesNotClaimTheCityWasChecked() throws Exception {
        setUpPlan();
        when(client.pasteVisa(any())).thenReturn(new PasteVisaResult("OK", null, "VFS_GLOBAL", List.of("VFS_GLOBAL"), "q",
                "www.netherlandsworldwide.nl", true, "MATCHES"));
        String html = mvc.perform(paste("AE", "FR", "text", "10.60.0.8")).andReturn().getResponse().getContentAsString();
        assertTrue(html.contains("same provider as our reviewed information"));
        assertTrue(html.contains("the city is not compared"));
    }
}
