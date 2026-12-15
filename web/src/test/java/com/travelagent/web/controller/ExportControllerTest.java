package com.travelagent.web.controller;

import static org.hamcrest.Matchers.containsString;
import static org.hamcrest.Matchers.not;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.travelagent.web.AbstractWebTest;
import java.nio.charset.StandardCharsets;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpSession;

class ExportControllerTest extends AbstractWebTest {

    private MockHttpSession arrange(String fixture) {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of("t1", "Jane Traveler"));
        when(client.result(id)).thenReturn(Optional.of(fixture(fixture)));
        owner.setAttribute("test-job", id);
        return owner;
    }

    private static UUID jobOf(MockHttpSession s) {
        return (UUID) s.getAttribute("test-job");
    }

    @Test
    void markdownContainsDisclaimerAndEscapesModelText() throws Exception {
        MockHttpSession s = arrange("plan-result-malicious.json");
        mvc.perform(get("/plans/" + jobOf(s) + "/export.md").session(s).with(remoteAddr("10.60.0.1")))
                .andExpect(status().isOk())
                .andExpect(header().string("Content-Disposition", containsString("attachment")))
                .andExpect(header().string("Content-Disposition", containsString("travel-plan-")))
                .andExpect(header().string("Content-Disposition", containsString(".md")))
                .andExpect(content().string(containsString("Disclaimer")))
                .andExpect(content().string(containsString("\\<script\\>")))
                .andExpect(content().string(not(containsString("<script>"))))
                .andExpect(content().string(not(containsString("[Official site]("))))
                .andExpect(content().string(not(containsString("[Form]("))))
                .andExpect(content().string(not(containsString("data:text/html"))))
                .andExpect(content().string(not(containsString("user:pass"))))
                .andExpect(content().string(containsString("unofficial site")));
    }

    @Test
    void markdownOfARegularPlanHasSectionsAndTables() throws Exception {
        MockHttpSession s = arrange("plan-result.json");
        String md = mvc.perform(get("/plans/" + jobOf(s) + "/export.md").session(s).with(remoteAddr("10.60.0.2")))
                .andExpect(status().isOk())
                .andReturn().getResponse().getContentAsString(StandardCharsets.UTF_8);
        for (String h : new String[] {"## Overview", "## Visa and entry requirements", "## Flights", "## Hotels",
                "## Itinerary", "## Food", "## Budget", "## Checklist"}) {
            assertTrue(md.contains(h), h);
        }
        assertTrue(md.contains("| Fee | Amount | Per | Note |"));
        assertTrue(md.contains("Jane Traveler"));
        assertTrue(md.contains("[France\\-Visas]") || md.contains("[France-Visas]"), "validated official link is exported");
    }

    @Test
    void jsonExportContainsTravelersMapAndPlan() throws Exception {
        MockHttpSession s = arrange("plan-result.json");
        mvc.perform(get("/plans/" + jobOf(s) + "/export.json").session(s).with(remoteAddr("10.60.0.3")))
                .andExpect(status().isOk())
                .andExpect(header().string("Content-Disposition", containsString(".json")))
                .andExpect(content().string(containsString("\"travelers\"")))
                .andExpect(content().string(containsString("\"t1\" : \"Jane Traveler\"")))
                .andExpect(content().string(containsString("\"contract_version\" : \"1.0\"")));
    }

    @Test
    void pdfExportIsAPdf() throws Exception {
        MockHttpSession s = arrange("plan-result.json");
        byte[] pdf = mvc.perform(get("/plans/" + jobOf(s) + "/export.pdf").session(s).with(remoteAddr("10.60.0.4")))
                .andExpect(status().isOk())
                .andExpect(header().string("Content-Type", containsString("application/pdf")))
                .andReturn().getResponse().getContentAsByteArray();
        assertEquals("%PDF", new String(pdf, 0, 4, StandardCharsets.US_ASCII));
    }

    @Test
    void pdfOfMaliciousPlanStillRenders() throws Exception {
        MockHttpSession s = arrange("plan-result-malicious.json");
        byte[] pdf = mvc.perform(get("/plans/" + jobOf(s) + "/export.pdf").session(s).with(remoteAddr("10.60.0.5")))
                .andExpect(status().isOk())
                .andReturn().getResponse().getContentAsByteArray();
        assertEquals("%PDF", new String(pdf, 0, 4, StandardCharsets.US_ASCII));
    }

    @Test
    void exportsRequireOwnership() throws Exception {
        MockHttpSession s = arrange("plan-result.json");
        for (String ext : new String[] {"md", "json", "pdf"}) {
            mvc.perform(get("/plans/" + jobOf(s) + "/export." + ext).session(strangerSession()).with(remoteAddr("10.60.0.6")))
                    .andExpect(status().isNotFound());
            mvc.perform(get("/plans/" + jobOf(s) + "/export." + ext).with(remoteAddr("10.60.0.6")))
                    .andExpect(status().isNotFound());
        }
    }

    @Test
    void print_view_has_picks_but_no_book_link() throws Exception {
        MockHttpSession s = arrange("plan-result-fare-picks.json");
        mvc.perform(get("/plans/" + jobOf(s) + "/print").session(s).with(remoteAddr("10.60.0.9")))
                .andExpect(status().isOk())
                .andExpect(content().string(containsString("Best balance")))
                .andExpect(content().string(containsString("We may earn a commission")))
                .andExpect(content().string(not(containsString("href=\"https://www.aviasales.com"))));
    }
}
