package com.travelagent.web.form;

import static org.junit.jupiter.api.Assertions.assertTrue;

import com.travelagent.web.TestForms;
import com.travelagent.web.form.Enums.AgeGroup;
import com.travelagent.web.form.Enums.DatesMode;
import jakarta.validation.ConstraintViolation;
import jakarta.validation.Validation;
import jakarta.validation.Validator;
import jakarta.validation.ValidatorFactory;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;
import java.util.Set;
import java.util.stream.Collectors;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;

class TripFormValidationTest {

    private static ValidatorFactory factory;
    private static Validator validator;

    @BeforeAll
    static void init() {
        factory = Validation.buildDefaultValidatorFactory();
        validator = factory.getValidator();
    }

    @AfterAll
    static void close() {
        factory.close();
    }

    private static Set<String> paths(TripForm form) {
        return validator.validate(form).stream()
                .map(v -> v.getPropertyPath().toString())
                .collect(Collectors.toSet());
    }

    private static void assertInvalid(TripForm form, String pathPrefix) {
        Set<String> p = paths(form);
        assertTrue(p.stream().anyMatch(s -> s.startsWith(pathPrefix)), "expected a violation at " + pathPrefix + " but got " + p);
    }

    @Test
    void validFormHasNoViolations() {
        Set<ConstraintViolation<TripForm>> v = validator.validate(TestForms.valid());
        assertTrue(v.isEmpty(), v.toString());
    }

    @Test
    void requiredFields() {
        TripForm f = TestForms.valid();
        f.setOriginCity(" ");
        f.setResidenceCountry(null);
        f.setDestinationCountry("");
        f.setTripPurpose(null);
        f.getBudget().setAmount(null);
        assertInvalid(f, "originCity");
        assertInvalid(f, "residenceCountry");
        assertInvalid(f, "destinationCountry");
        assertInvalid(f, "tripPurpose");
        assertInvalid(f, "budget.amount");
    }

    @Test
    void invalidCountryAndCurrencyCodes() {
        TripForm f = TestForms.valid();
        f.setResidenceCountry("ZZ");
        f.getBudget().setCurrency("XXQ");
        assertInvalid(f, "residenceCountry");
        assertInvalid(f, "budget.currency");
    }

    @Test
    void travelerNamePattern() {
        TripForm f = TestForms.valid();
        f.getTravelers().get(0).setFullName("R2-D2 <script>");
        assertInvalid(f, "travelers[0].fullName");
        f.getTravelers().get(0).setFullName("");
        assertInvalid(f, "travelers[0].fullName");
        f.getTravelers().get(0).setFullName("Zoë O'Brien-Smith Jr.");
        assertTrue(paths(f).stream().noneMatch(p -> p.contains("fullName")));
    }

    @Test
    void passportMustNotBeExpired() {
        TripForm f = TestForms.valid();
        f.getTravelers().get(0).setPassportExpiry(LocalDate.now().minusDays(1));
        assertInvalid(f, "travelers[0].passportExpiry");
        f.getTravelers().get(0).setPassportExpiry(null);
        assertInvalid(f, "travelers[0].passportExpiry");
    }

    @Test
    void tooManyTravelers() {
        TripForm f = TestForms.valid();
        for (int i = 0; i < 9; i++) {
            f.getTravelers().add(TestForms.extraTraveler("Extra Person"));
        }
        assertInvalid(f, "travelers");
    }

    @Test
    void atMostThreeNationalitiesAndAtLeastOne() {
        TripForm f = TestForms.valid();
        f.getTravelers().get(0).setNationalities(new ArrayList<>(List.of("LB", "CA", "FR", "US")));
        assertInvalid(f, "travelers[0].nationalities");
        f.getTravelers().get(0).setNationalities(new ArrayList<>(java.util.Arrays.asList(null, "")));
        assertInvalid(f, "travelers[0].nationalities");
    }

    @Test
    void dobOrAgeGroupIsRequiredAndChildNeedsAge() {
        TripForm f = TestForms.valid();
        TripForm.TravelerForm t = f.getTravelers().get(0);
        t.setDateOfBirth(null);
        assertInvalid(f, "travelers[0].ageGroup");
        t.setAgeGroup(AgeGroup.CHILD);
        assertInvalid(f, "travelers[0].childAge");
        t.setChildAge(8);
        assertTrue(paths(f).stream().noneMatch(p -> p.startsWith("travelers[0]")), paths(f).toString());
    }

    @Test
    void exactDatesRules() {
        TripForm f = TestForms.valid();
        f.getDates().setStartDate(LocalDate.now().minusDays(2));
        assertInvalid(f, "dates.startDate");

        f = TestForms.valid();
        f.getDates().setEndDate(f.getDates().getStartDate());
        assertInvalid(f, "dates.endDate");

        f = TestForms.valid();
        f.getDates().setEndDate(f.getDates().getStartDate().plusDays(61));
        assertInvalid(f, "dates.endDate");
    }

    @Test
    void flexibleDatesRules() {
        TripForm f = TestForms.valid();
        f.getDates().setMode(DatesMode.FLEXIBLE);
        f.getDates().setWindowStart(LocalDate.now().plusDays(30));
        f.getDates().setWindowEnd(LocalDate.now().plusDays(40));
        f.getDates().setLengthDays(10);
        f.getDates().setFlexDays(0);
        assertTrue(paths(f).stream().noneMatch(p -> p.startsWith("dates")), paths(f).toString());

        f.getDates().setLengthDays(30); // window is 11 days, flex 0
        assertInvalid(f, "dates.lengthDays");

        f.getDates().setLengthDays(0);
        assertInvalid(f, "dates.lengthDays");

        f.getDates().setLengthDays(5);
        f.getDates().setWindowEnd(LocalDate.now().plusDays(20));
        assertInvalid(f, "dates.windowEnd");
    }

    @Test
    void consentsAreRequired() {
        TripForm f = TestForms.valid();
        f.setConsentAiProcessing(false);
        f.setAcknowledgeDisclaimer(false);
        assertInvalid(f, "consentAiProcessing");
        assertInvalid(f, "acknowledgeDisclaimer");
    }

    @Test
    void budgetRules() {
        TripForm f = TestForms.valid();
        f.getBudget().setAmount(new java.math.BigDecimal("-5"));
        assertInvalid(f, "budget.amount");
        f.getBudget().setAmount(new java.math.BigDecimal("20000000"));
        assertInvalid(f, "budget.amount");
        f = TestForms.valid();
        f.getBudget().setCovers(new java.util.HashSet<>());
        assertInvalid(f, "budget.covers");
    }

    @Test
    void controlCharactersAreRejected() {
        TripForm f = TestForms.valid();
        f.setOriginCity("Dub\u0000ai");
        assertInvalid(f, "originCity");
    }

    @Test
    void starRangeAndAirlineCodes() {
        TripForm f = TestForms.valid();
        f.getPreferences().getAccommodation().setMinStars(5);
        f.getPreferences().getAccommodation().setMaxStars(3);
        f.getPreferences().getFlights().setPreferredAirlines("EMIRATES");
        assertInvalid(f, "preferences.accommodation");
        assertInvalid(f, "preferences.flights.preferredAirlines");
    }
}
