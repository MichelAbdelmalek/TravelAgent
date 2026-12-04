package com.travelagent.web.mapping;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.travelagent.web.TestForms;
import com.travelagent.web.client.AgentJson;
import com.travelagent.web.contract.PlanRequest;
import com.travelagent.web.form.Enums.DatesMode;
import com.travelagent.web.form.TripForm;
import java.time.LocalDate;
import java.util.List;
import org.junit.jupiter.api.Test;

class TripFormMapperTest {

    private final TripFormMapper mapper = new TripFormMapper();
    private final LocalDate today = TestForms.today();

    @Test
    void newFieldsAreAbsentFromTheJsonWhenUnset() throws Exception {
        String json = AgentJson.lenient().writeValueAsString(mapper.map(TestForms.valid(), today).request());
        assertFalse(json.contains("skip_dates"), json);
        assertFalse(json.contains("arranged"), json);
    }

    @Test
    void newFieldsArePresentWhenSet() throws Exception {
        TripForm form = TestForms.valid();
        LocalDate start = form.getDates().getStartDate();
        form.getDates().setSkipDates(new java.util.ArrayList<>(java.util.Arrays.asList(
                start.plusDays(5), null, start.plusDays(2), start.plusDays(5))));
        form.getPreferences().getAccommodation().setArranged(true);
        PlanRequest req = mapper.map(form, today).request();
        assertEquals(List.of(start.plusDays(2).toString(), start.plusDays(5).toString()), req.dates().skipDates());
        assertEquals(Boolean.TRUE, req.preferences().accommodation().arranged());
        String json = AgentJson.lenient().writeValueAsString(req);
        assertTrue(json.contains("\"skip_dates\":[\"" + start.plusDays(2) + "\""), json);
        assertTrue(json.contains("\"arranged\":true"), json);
        // flexible dates never carry skip dates
        form.getDates().setMode(DatesMode.FLEXIBLE);
        form.getDates().setWindowStart(start);
        form.getDates().setWindowEnd(start.plusDays(20));
        form.getDates().setLengthDays(7);
        assertNull(mapper.map(form, today).request().dates().skipDates());
    }

    @Test
    void assignsRefsInFormOrder() {
        TripForm form = TestForms.valid();
        form.getTravelers().add(TestForms.extraTraveler("Kid Traveler"));
        TripFormMapper.MappedRequest m = mapper.map(form, today);

        assertEquals(List.of("t1", "t2"), m.request().travelers().stream().map(PlanRequest.Traveler::ref).toList());
        assertEquals(TestForms.NAME, m.refToName().get("t1"));
        assertEquals("Kid Traveler", m.refToName().get("t2"));
    }

    @Test
    void serializedRequestContainsNeitherNamesNorDatesOfBirth() throws Exception {
        TripForm form = TestForms.valid();
        form.getTravelers().add(TestForms.extraTraveler("Kid Traveler"));
        String json = AgentJson.lenient().writeValueAsString(mapper.map(form, today).request());

        assertFalse(json.contains("Jane"), json);
        assertFalse(json.contains("Kid"), json);
        assertFalse(json.contains("Traveler"), json);
        assertFalse(json.contains("1988-04-10"), json);
        assertFalse(json.contains("2019-09-01"), json);
        assertFalse(json.toLowerCase().contains("full_name"), json);
        assertFalse(json.toLowerCase().contains("date_of_birth"), json);
        assertTrue(json.contains("\"age_at_departure\""));
        assertTrue(json.contains("\"trip_purpose\""));
    }

    @Test
    void ageAtDepartureHandlesBirthdayEdge() {
        TripForm form = TestForms.valid();
        form.getTravelers().get(0).setDateOfBirth(LocalDate.of(2000, 6, 15));

        form.getDates().setStartDate(LocalDate.of(2027, 6, 14));
        assertEquals(26, mapper.map(form, today).request().travelers().get(0).ageAtDeparture());

        form.getDates().setStartDate(LocalDate.of(2027, 6, 15));
        assertEquals(27, mapper.map(form, today).request().travelers().get(0).ageAtDeparture());
    }

    @Test
    void flexibleModeUsesWindowStartForAgeAndSendsWindowFields() {
        TripForm form = TestForms.valid();
        form.getTravelers().get(0).setDateOfBirth(LocalDate.of(2000, 6, 15));
        form.getDates().setMode(DatesMode.FLEXIBLE);
        form.getDates().setWindowStart(LocalDate.of(2027, 6, 20));
        form.getDates().setWindowEnd(LocalDate.of(2027, 7, 20));
        form.getDates().setLengthDays(10);
        form.getDates().setFlexDays(2);

        PlanRequest req = mapper.map(form, today).request();
        assertEquals(27, req.travelers().get(0).ageAtDeparture());
        assertEquals("FLEXIBLE", req.dates().mode());
        assertEquals("2027-06-20", req.dates().windowStart());
        assertNull(req.dates().startDate());
        assertEquals(10, req.dates().lengthDays());
        assertEquals(2, req.dates().flexDays());
    }

    @Test
    void ageGroupFallbackAndDerivation() {
        TripForm form = TestForms.valid();
        TripForm.TravelerForm t = form.getTravelers().get(0);
        t.setDateOfBirth(null);
        t.setAgeGroup(com.travelagent.web.form.Enums.AgeGroup.SENIOR);
        PlanRequest.Traveler senior = mapper.map(form, today).request().travelers().get(0);
        assertEquals(70, senior.ageAtDeparture());
        assertEquals("SENIOR", senior.ageGroup());

        t.setAgeGroup(com.travelagent.web.form.Enums.AgeGroup.CHILD);
        t.setChildAge(7);
        PlanRequest.Traveler child = mapper.map(form, today).request().travelers().get(0);
        assertEquals(7, child.ageAtDeparture());
        assertEquals("CHILD", child.ageGroup());
    }

    @Test
    void normalizesCodesAndLists() {
        PlanRequest req = mapper.map(TestForms.valid(), today).request();
        assertEquals("DXB", req.origin().airportIata());
        assertEquals("AE", req.residence().country());
        assertEquals(List.of("Paris", "Nice"), req.destination().cities());
        assertEquals("1.0", req.contractVersion());
        assertEquals(8, req.options().sections().size());
        assertEquals(List.of("LB"), req.travelers().get(0).nationalities());
    }

    @Test
    void namesTypedIntoNotesAreReplacedByTheRef() {
        TripForm form = TestForms.valid();
        form.getPreferences().setNotes("Jane wants a quiet room");
        form.getDiet().setNotes("Jane Traveler is vegetarian");
        PlanRequest req = mapper.map(form, today).request();
        assertEquals("t1 wants a quiet room", req.preferences().notes());
        assertEquals("t1 is vegetarian", req.dietary().notes());
    }

    @Test
    void blankPriorVisaRowsAreDropped() {
        TripForm form = TestForms.valid();
        form.getTravelers().get(0).getPriorVisas().add(new TripForm.PriorVisaForm());
        TripForm.PriorVisaForm real = new TripForm.PriorVisaForm();
        real.setCountry("fr");
        real.setVisaType("Schengen C");
        real.setIssuedYear(2024);
        form.getTravelers().get(0).getPriorVisas().add(real);

        List<PlanRequest.PriorVisa> visas = mapper.map(form, today).request().travelers().get(0).priorVisas();
        assertEquals(1, visas.size());
        assertEquals("FR", visas.get(0).country());
    }
}
