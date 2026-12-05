package com.travelagent.web.mapping;

import com.travelagent.web.contract.PlanRequest;
import com.travelagent.web.form.Enums.AgeGroup;
import com.travelagent.web.form.Enums.DatesMode;
import com.travelagent.web.form.Enums.ResidenceStatus;
import com.travelagent.web.form.TripForm;
import java.time.LocalDate;
import java.time.Period;
import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.stream.Collectors;
import org.springframework.stereotype.Component;

/**
 * Maps the wizard form to the agent contract and pseudonymizes it: travelers become refs t1..tN with their
 * age at departure, and names / dates of birth never leave this class (they are returned separately in
 * {@link MappedRequest#refToName()} and stay in the web app). Names that a user typed into free-text notes
 * are replaced by the traveler ref as a best effort.
 */
@Component
public class TripFormMapper {

    public static final String CONTRACT_VERSION = "1.0";
    static final int MAX_LIST_ITEMS = 10;
    static final int MAX_TEXT = 300;
    static final int MAX_NOTES = 500;

    public record MappedRequest(PlanRequest request, Map<String, String> refToName) {
    }

    public MappedRequest map(TripForm form, LocalDate today) {
        Map<String, String> refToName = new LinkedHashMap<>();
        List<PlanRequest.Traveler> travelers = new ArrayList<>();
        LocalDate departure = departureDate(form, today);

        int i = 1;
        for (TripForm.TravelerForm t : form.getTravelers()) {
            String ref = "t" + i++;
            refToName.put(ref, clean(t.getFullName(), 100));
            travelers.add(mapTraveler(ref, t, departure));
        }

        Map<String, String> nameToRef = new LinkedHashMap<>();
        refToName.forEach((ref, name) -> {
            if (name != null && !name.isBlank()) {
                nameToRef.put(name, ref);
            }
        });

        PlanRequest.Residence residence = new PlanRequest.Residence(
                upper(form.getResidenceCountry()),
                form.getResidenceStatus() == null ? ResidenceStatus.OTHER.name() : form.getResidenceStatus().name(),
                form.getResidenceStatus() == ResidenceStatus.CITIZEN ? null : blankToNull(clean(form.getPermitType(), 120)),
                form.getResidenceStatus() == ResidenceStatus.CITIZEN || form.getPermitExpiry() == null
                        ? null : form.getPermitExpiry().toString(),
                blankToNull(clean(form.getResidenceCity(), 80)));

        PlanRequest.Origin origin = new PlanRequest.Origin(
                clean(form.getOriginCity(), 80),
                blankToNull(upper(form.getOriginAirport())));

        PlanRequest.Destination destination = new PlanRequest.Destination(
                upper(form.getDestinationCountry()),
                splitList(form.getDestinationCities(), 6, 80));

        PlanRequest.Dates dates = mapDates(form.getDates());

        TripForm.BudgetForm b = form.getBudget();
        PlanRequest.Budget budget = new PlanRequest.Budget(
                b.getAmount(),
                upper(b.getCurrency()),
                b.getScope().name(),
                names(b.getCovers()));

        TripForm.DietForm d = form.getDiet();
        PlanRequest.Dietary dietary = new PlanRequest.Dietary(
                names(d.getTags()),
                splitList(redact(d.getAllergies(), nameToRef), MAX_LIST_ITEMS, MAX_TEXT),
                blankToNull(redact(clean(d.getNotes(), MAX_NOTES), nameToRef)));

        TripForm.PreferencesForm p = form.getPreferences();
        TripForm.AccommodationPrefsForm a = p.getAccommodation();
        TripForm.FlightPrefsForm f = p.getFlights();
        TripForm.AccessibilityForm acc = p.getAccessibility();

        PlanRequest.Preferences prefs = new PlanRequest.Preferences(
                p.getPace().name(),
                names(p.getTravelStyles()),
                splitList(redact(p.getInterests(), nameToRef), MAX_LIST_ITEMS, MAX_TEXT),
                new PlanRequest.Accommodation(a.getMinStars(), a.getMaxStars(), names(a.getTypes()),
                        a.getRooms() == null ? 1 : a.getRooms(), names(a.getMustHave()),
                        a.isArranged() ? Boolean.TRUE : null),
                new PlanRequest.FlightPrefs(f.getCabinClass().name(), f.getMaxStops(),
                        splitList(upper(f.getPreferredAirlines()), 5, 2),
                        f.isAvoidOvernight(), f.getCheckedBags() == null ? 0 : f.getCheckedBags()),
                new PlanRequest.Accessibility(acc.isWheelchair(), acc.isLimitedWalking(), acc.isStepFreeRequired(),
                        redact(clean(acc.getNotes(), MAX_TEXT), nameToRef)),
                blankToNull(p.getOutputLanguage()) == null ? "en" : p.getOutputLanguage().toLowerCase(Locale.ROOT),
                blankToNull(redact(clean(p.getNotes(), MAX_NOTES), nameToRef)));

        PlanRequest request = new PlanRequest(
                CONTRACT_VERSION,
                prefs.outputLanguage(),
                form.getTripPurpose().name(),
                residence,
                origin,
                destination,
                dates,
                travelers,
                budget,
                dietary,
                prefs,
                new PlanRequest.Options(List.of("VISA", "FLIGHTS", "HOTELS", "ITINERARY", "DINING", "BUDGET",
                        "ESSENTIALS", "CHECKLIST")));
        return new MappedRequest(request, refToName);
    }

    // ------------------------------------------------------------------

    private PlanRequest.Traveler mapTraveler(String ref, TripForm.TravelerForm t, LocalDate departure) {
        int age = ageAtDeparture(t, departure);
        List<String> nationalities = t.getNationalities() == null ? List.of() : t.getNationalities().stream()
                .filter(n -> n != null && !n.isBlank())
                .map(TripFormMapper::upper)
                .distinct()
                .limit(3)
                .collect(Collectors.toList());
        List<PlanRequest.PriorVisa> visas = new ArrayList<>();
        if (t.getPriorVisas() != null) {
            for (TripForm.PriorVisaForm v : t.getPriorVisas()) {
                if (v == null || v.empty() || v.getCountry() == null || v.getCountry().isBlank()) {
                    continue;
                }
                visas.add(new PlanRequest.PriorVisa(upper(v.getCountry()),
                        // visa_type is required (non-null) on the wire; the form allows it blank.
                        java.util.Objects.requireNonNullElse(blankToNull(clean(v.getVisaType(), MAX_TEXT)),
                                "Unspecified"),
                        v.getIssuedYear(), v.isRefused()));
                if (visas.size() == 5) {
                    break;
                }
            }
        }
        return new PlanRequest.Traveler(ref, age, AgeGroup.forAge(age).name(), nationalities,
                t.getPassportExpiry() == null ? null : t.getPassportExpiry().toString(), visas);
    }

    static LocalDate departureDate(TripForm form, LocalDate today) {
        TripForm.DatesForm d = form.getDates();
        LocalDate dep = d.getMode() == DatesMode.FLEXIBLE ? d.getWindowStart() : d.getStartDate();
        return dep != null ? dep : today;
    }

    static int ageAtDeparture(TripForm.TravelerForm t, LocalDate departure) {
        if (t.getDateOfBirth() != null) {
            int years = Period.between(t.getDateOfBirth(), departure).getYears();
            return Math.max(0, years);
        }
        AgeGroup g = t.getAgeGroup() == null ? AgeGroup.ADULT : t.getAgeGroup();
        return switch (g) {
            case ADULT -> 30;
            case SENIOR -> 70;
            case TEEN -> 15;
            case CHILD -> t.getChildAge() != null ? t.getChildAge() : 7;
            case INFANT -> t.getChildAge() != null ? Math.min(t.getChildAge(), 1) : 1;
        };
    }

    private static PlanRequest.Dates mapDates(TripForm.DatesForm d) {
        if (d.getMode() == DatesMode.FLEXIBLE) {
            return new PlanRequest.Dates("FLEXIBLE", null, null,
                    iso(d.getWindowStart()), iso(d.getWindowEnd()),
                    d.getLengthDays(), d.getFlexDays() == null ? 0 : d.getFlexDays(), null);
        }
        List<String> skip = d.getSkipDates() == null ? List.of() : d.getSkipDates().stream()
                .filter(java.util.Objects::nonNull).distinct().sorted().map(TripFormMapper::iso).toList();
        return new PlanRequest.Dates("EXACT", iso(d.getStartDate()), iso(d.getEndDate()), null, null, null, null,
                skip.isEmpty() ? null : skip);
    }

    private static String iso(LocalDate d) {
        return d == null ? null : d.toString();
    }

    private static List<String> names(Collection<? extends Enum<?>> values) {
        if (values == null) {
            return List.of();
        }
        return values.stream().filter(java.util.Objects::nonNull)
                .sorted().map(Enum::name).collect(Collectors.toList());
    }

    static List<String> splitList(String csv, int maxItems, int maxLen) {
        if (csv == null || csv.isBlank()) {
            return List.of();
        }
        List<String> out = new ArrayList<>();
        for (String part : csv.split("[,;\\n]")) {
            String s = clean(part, maxLen);
            if (s != null && !s.isBlank() && !out.contains(s)) {
                out.add(s);
                if (out.size() == maxItems) {
                    break;
                }
            }
        }
        return out;
    }

    /** Trims, strips control characters (keeping newlines) and truncates. */
    static String clean(String s, int maxLen) {
        if (s == null) {
            return null;
        }
        StringBuilder sb = new StringBuilder(s.length());
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            if (c == '\n' || c == '\t' || !Character.isISOControl(c)) {
                sb.append(c == '\t' ? ' ' : c);
            }
        }
        String out = sb.toString().strip();
        return out.length() > maxLen ? out.substring(0, maxLen) : out;
    }

    private static String upper(String s) {
        return s == null ? null : s.trim().toUpperCase(Locale.ROOT);
    }

    private static String blankToNull(String s) {
        return s == null || s.isBlank() ? null : s;
    }

    /** Replaces traveler names (full names and name parts of 4+ letters) in free text with their ref. */
    static String redact(String text, Map<String, String> nameToRef) {
        if (text == null || text.isBlank() || nameToRef.isEmpty()) {
            return text;
        }
        String out = text;
        for (Map.Entry<String, String> e : nameToRef.entrySet()) {
            out = replaceWord(out, e.getKey(), e.getValue());
            for (String part : e.getKey().split("\\s+")) {
                if (part.length() >= 4) {
                    out = replaceWord(out, part, e.getValue());
                }
            }
        }
        return out;
    }

    private static String replaceWord(String text, String word, String replacement) {
        Pattern p = Pattern.compile("(?<![\\p{L}\\p{M}])" + Pattern.quote(word) + "(?![\\p{L}\\p{M}])",
                Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE);
        Matcher m = p.matcher(text);
        return m.replaceAll(Matcher.quoteReplacement(replacement));
    }
}
