package com.travelagent.web.controller;

import static org.hamcrest.Matchers.containsString;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.model;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.redirectedUrlPattern;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.view;

import com.travelagent.web.AbstractWebTest;
import com.travelagent.web.TestForms;
import com.travelagent.web.client.AgentServiceException;
import com.travelagent.web.contract.PlanAccepted;
import com.travelagent.web.contract.PlanRequest;
import com.travelagent.web.session.JobOwnershipRegistry;
import java.time.LocalDate;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.mock.web.MockHttpSession;
import org.springframework.test.web.servlet.MvcResult;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;

class PlanWizardControllerTest extends AbstractWebTest {

    private static MockHttpServletRequestBuilder validPost(String ip) {
        LocalDate today = TestForms.today();
        return post("/plan").with(csrf()).with(remoteAddr(ip))
                .param("travelers[0].fullName", "Jane Traveler")
                .param("travelers[0].nationalities[0]", "LB")
                .param("travelers[0].nationalities[1]", "")
                .param("travelers[0].dateOfBirth", "1988-04-10")
                .param("travelers[0].passportExpiry", today.plusYears(3).toString())
                .param("residenceCountry", "AE")
                .param("residenceStatus", "RESIDENCE_PERMIT")
                .param("originCity", "Dubai")
                .param("originAirport", "dxb")
                .param("destinationCountry", "FR")
                .param("destinationCities", "Paris, Nice")
                .param("tripPurpose", "TOURISM")
                .param("dates.mode", "EXACT")
                .param("dates.startDate", today.plusDays(60).toString())
                .param("dates.endDate", today.plusDays(70).toString())
                .param("budget.amount", "9000")
                .param("budget.currency", "USD")
                .param("budget.scope", "TOTAL")
                .param("budget.covers", "FLIGHTS", "ACCOMMODATION", "FOOD")
                .param("preferences.pace", "BALANCED")
                .param("preferences.outputLanguage", "en")
                .param("preferences.flights.cabinClass", "ECONOMY")
                .param("preferences.accommodation.rooms", "1")
                .param("consentAiProcessing", "true")
                .param("acknowledgeDisclaimer", "true");
    }

    @Test
    void postWithoutCsrfTokenIsForbidden() throws Exception {
        mvc.perform(post("/plan").with(remoteAddr("10.30.0.1")).param("originCity", "Dubai"))
                .andExpect(status().isForbidden());
        verify(client, never()).submit(any());
    }

    @Test
    void newFormRendersWizardWithTemplates() throws Exception {
        mvc.perform(get("/plan/new").with(remoteAddr("10.30.0.2")))
                .andExpect(status().isOk())
                .andExpect(view().name("wizard"))
                .andExpect(content().string(containsString("Plan your trip")))
                .andExpect(content().string(containsString("id=\"traveler-template\"")))
                .andExpect(content().string(containsString("name=\"travelers[0].fullName\"")))
                .andExpect(content().string(containsString("name=\"travelers[__i__].fullName\"")))
                .andExpect(content().string(containsString("name=\"consentAiProcessing\"")));
    }

    @Test
    void invalidFormIsRerenderedWithErrorsAndOpensTheFirstErrorStep() throws Exception {
        mvc.perform(post("/plan").with(csrf()).with(remoteAddr("10.30.0.3")))
                .andExpect(status().isOk())
                .andExpect(view().name("wizard"))
                .andExpect(model().attributeHasErrors("tripForm"))
                .andExpect(model().attribute("startStep", 1))
                .andExpect(content().string(containsString("Please check the form")));
        verify(client, never()).submit(any());
    }

    @Test
    void skipDateOutsideTheTripIsAFieldErrorOnTheDatesStep() throws Exception {
        LocalDate today = TestForms.today();
        mvc.perform(validPost("10.30.0.40").param("dates.skipDates[0]", today.plusDays(80).toString()))
                .andExpect(status().isOk())
                .andExpect(view().name("wizard"))
                .andExpect(model().attributeHasFieldErrors("tripForm", "dates.skipDates"))
                .andExpect(model().attribute("startStep", 3));
        verify(client, never()).submit(any());
    }

    @Test
    void skipDatesAndArrangedReachTheAgentRequest() throws Exception {
        LocalDate today = TestForms.today();
        UUID jobId = UUID.randomUUID();
        when(client.submit(any())).thenReturn(new PlanAccepted(jobId.toString(), "QUEUED", null, null));
        mvc.perform(validPost("10.30.0.41")
                        .param("dates.skipDates[0]", today.plusDays(63).toString())
                        .param("dates.skipDates[1]", "")
                        .param("preferences.accommodation.arranged", "true"))
                .andExpect(status().is3xxRedirection());
        ArgumentCaptor<PlanRequest> captor = ArgumentCaptor.forClass(PlanRequest.class);
        verify(client).submit(captor.capture());
        assertEquals(java.util.List.of(today.plusDays(63).toString()), captor.getValue().dates().skipDates());
        assertEquals(Boolean.TRUE, captor.getValue().preferences().accommodation().arranged());
    }

    @Test
    void newFormShowsTheTwoOptionalControls() throws Exception {
        mvc.perform(get("/plan/new").with(remoteAddr("10.30.0.42")))
                .andExpect(content().string(containsString("Days you already planned (optional)")))
                .andExpect(content().string(containsString("My stay is already arranged")))
                .andExpect(content().string(containsString("data-action=\"add-skip-date\"")));
    }

    @Test
    void errorInALaterStepOpensThatStep() throws Exception {
        mvc.perform(validPost("10.30.0.4").with(r -> { r.setParameter("budget.amount", "-1"); return r; }))
                .andExpect(status().isOk())
                .andExpect(model().attribute("startStep", 4));
    }

    @Test
    void validFormIsSubmittedAndOwnershipRegistered() throws Exception {
        UUID jobId = UUID.randomUUID();
        when(client.submit(any())).thenReturn(new PlanAccepted(jobId.toString(), "QUEUED", null, null));

        MvcResult result = mvc.perform(validPost("10.30.0.5"))
                .andExpect(status().is3xxRedirection())
                .andExpect(redirectedUrlPattern("/plans/*/status"))
                .andReturn();

        ArgumentCaptor<PlanRequest> captor = ArgumentCaptor.forClass(PlanRequest.class);
        verify(client).submit(captor.capture());
        PlanRequest sent = captor.getValue();
        assertEquals("t1", sent.travelers().get(0).ref());
        assertEquals("DXB", sent.origin().airportIata());
        assertEquals(java.util.List.of("Paris", "Nice"), sent.destination().cities());

        MockHttpSession session = (MockHttpSession) result.getRequest().getSession(false);
        String token = (String) session.getAttribute(JobOwnershipRegistry.OWNER_ATTR);
        var owned = registry.find(token, jobId);
        assertTrue(owned.isPresent());
        assertEquals("Jane Traveler", owned.get().refToName().get("t1"));
        assertTrue(registry.find(UUID.randomUUID().toString(), jobId).isEmpty());
    }

    @Test
    void busyServiceKeepsTheFormAndShowsAFriendlyMessage() throws Exception {
        when(client.submit(any())).thenThrow(new AgentServiceException.Unavailable("busy", 503));
        mvc.perform(validPost("10.30.0.6"))
                .andExpect(status().isServiceUnavailable())
                .andExpect(view().name("wizard"))
                .andExpect(content().string(containsString("busy right now")))
                .andExpect(content().string(containsString("value=\"Jane Traveler\"")));
    }

    @Test
    void agentRejectionBecomesAGenericFormError() throws Exception {
        when(client.submit(any())).thenThrow(new AgentServiceException.Validation(java.util.List.of(
                new com.travelagent.web.contract.ApiError.Detail("travelers[0].passport_expiry", "must be after trip end date"))));
        mvc.perform(validPost("10.30.0.7"))
                .andExpect(status().isOk())
                .andExpect(view().name("wizard"))
                .andExpect(content().string(containsString("could not accept some of your details")));
    }

    @Test
    void nonJavascriptAddTravelerAddsARow() throws Exception {
        mvc.perform(post("/plan/new").with(csrf()).with(remoteAddr("10.30.0.8"))
                        .param("travelers[0].fullName", "Jane Traveler")
                        .param("addTraveler", "1"))
                .andExpect(status().isOk())
                .andExpect(view().name("wizard"))
                .andExpect(content().string(containsString("name=\"travelers[1].fullName\"")));
    }

    @Test
    void sixthSubmissionWithinTheHourIsRateLimited() throws Exception {
        UUID jobId = UUID.randomUUID();
        when(client.submit(any())).thenReturn(new PlanAccepted(jobId.toString(), "QUEUED", null, null));
        for (int i = 0; i < 5; i++) {
            mvc.perform(validPost("10.30.9.9")).andExpect(status().is3xxRedirection());
        }
        mvc.perform(validPost("10.30.9.9")).andExpect(status().isTooManyRequests());
    }
}
