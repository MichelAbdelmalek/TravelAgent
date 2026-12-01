package com.travelagent.web;

import com.travelagent.web.form.Enums.DatesMode;
import com.travelagent.web.form.Enums.ResidenceStatus;
import com.travelagent.web.form.TripForm;
import java.math.BigDecimal;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.List;

/** Builders for forms used across tests. */
public final class TestForms {

    public static final String NAME = "Jane Traveler";
    public static final LocalDate DOB = LocalDate.of(1988, 4, 10);

    private TestForms() {
    }

    public static LocalDate today() {
        return LocalDate.now(ZoneOffset.UTC);
    }

    /** A form that passes validation: one adult, exact dates 60-70 days from now. */
    public static TripForm valid() {
        TripForm f = new TripForm();
        TripForm.TravelerForm t = f.getTravelers().get(0);
        t.setFullName(NAME);
        t.setNationalities(new ArrayList<>(List.of("LB")));
        t.setDateOfBirth(DOB);
        t.setPassportExpiry(today().plusYears(3));
        f.setResidenceCountry("AE");
        f.setResidenceStatus(ResidenceStatus.RESIDENCE_PERMIT);
        f.setOriginCity("Dubai");
        f.setOriginAirport("dxb");
        f.setDestinationCountry("FR");
        f.setDestinationCities("Paris, Nice, Paris");
        f.getDates().setMode(DatesMode.EXACT);
        f.getDates().setStartDate(today().plusDays(60));
        f.getDates().setEndDate(today().plusDays(70));
        f.getBudget().setAmount(new BigDecimal("9000"));
        f.setConsentAiProcessing(true);
        f.setAcknowledgeDisclaimer(true);
        return f;
    }

    public static TripForm.TravelerForm extraTraveler(String name) {
        TripForm.TravelerForm t = new TripForm.TravelerForm();
        t.setFullName(name);
        t.setNationalities(new ArrayList<>(List.of("CA")));
        t.setDateOfBirth(LocalDate.of(2019, 9, 1));
        t.setPassportExpiry(today().plusYears(2));
        return t;
    }
}
