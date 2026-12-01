package com.travelagent.web.contract;

import java.math.BigDecimal;
import java.util.List;

/**
 * Request sent to the agent service (snake_case on the wire via the agent ObjectMapper).
 * There is deliberately no field for names, dates of birth or document numbers.
 */
public record PlanRequest(
        String contractVersion,
        String locale,
        String tripPurpose,
        Residence residence,
        Origin origin,
        Destination destination,
        Dates dates,
        List<Traveler> travelers,
        Budget budget,
        Dietary dietary,
        Preferences preferences,
        Options options) {

    public record Residence(String country, String status, String permitType, String permitExpiry) {
    }

    public record Origin(String city, String airportIata) {
    }

    public record Destination(String country, List<String> cities) {
    }

    public record Dates(
            String mode,
            String startDate,
            String endDate,
            String windowStart,
            String windowEnd,
            Integer lengthDays,
            Integer flexDays) {
    }

    public record Traveler(
            String ref,
            int ageAtDeparture,
            String ageGroup,
            List<String> nationalities,
            String passportExpiry,
            List<PriorVisa> priorVisas) {
    }

    public record PriorVisa(String country, String visaType, Integer issuedYear, boolean refused) {
    }

    public record Budget(BigDecimal amount, String currency, String scope, List<String> covers) {
    }

    public record Dietary(List<String> tags, List<String> allergies, String notes) {
    }

    public record Preferences(
            String pace,
            List<String> travelStyles,
            List<String> interests,
            Accommodation accommodation,
            FlightPrefs flights,
            Accessibility accessibility,
            String outputLanguage,
            String notes) {
    }

    public record Accommodation(
            Integer minStars,
            Integer maxStars,
            List<String> types,
            Integer rooms,
            List<String> mustHave) {
    }

    public record FlightPrefs(
            String cabinClass,
            Integer maxStops,
            List<String> preferredAirlines,
            boolean avoidOvernight,
            Integer checkedBags) {
    }

    public record Accessibility(
            boolean wheelchair,
            boolean limitedWalking,
            boolean stepFreeRequired,
            String notes) {
    }

    public record Options(List<String> sections) {
    }
}
