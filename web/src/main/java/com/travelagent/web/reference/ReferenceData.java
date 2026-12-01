package com.travelagent.web.reference;

import com.travelagent.web.form.Enums;
import com.travelagent.web.view.Fmt;
import java.util.Arrays;
import java.util.Comparator;
import java.util.Currency;
import java.util.List;
import java.util.Locale;
import java.util.stream.Collectors;
import org.springframework.stereotype.Component;

/** Option lists for the wizard (exposed to templates as {@code ref}). */
@Component
public class ReferenceData {

    public record Option(String value, String label) {
    }

    private static final List<String> COMMON_CURRENCIES = List.of(
            "USD", "EUR", "GBP", "AED", "SAR", "QAR", "KWD", "BHD", "OMR", "LBP", "EGP", "JOD", "TRY", "CHF",
            "CAD", "AUD", "NZD", "JPY", "CNY", "INR", "SGD", "HKD", "KRW", "THB", "MYR", "IDR", "PHP", "VND",
            "ZAR", "MAD", "BRL", "MXN", "ARS", "COP", "SEK", "NOK", "DKK", "PLN", "CZK", "HUF", "RON", "ILS");

    private static final List<String> LANGUAGES = List.of(
            "en", "fr", "es", "de", "ar", "it", "pt", "nl", "tr", "ru", "zh", "ja", "ko", "hi");

    private final List<Option> countries;
    private final List<Option> currencies;
    private final List<Option> languages;

    public ReferenceData() {
        this.countries = Arrays.stream(Locale.getISOCountries())
                .map(code -> new Option(code, Locale.of("", code).getDisplayCountry(Locale.ENGLISH)))
                .filter(o -> !o.label().isBlank() && !o.label().equals(o.value()))
                .sorted(Comparator.comparing(Option::label))
                .collect(Collectors.toUnmodifiableList());
        this.currencies = COMMON_CURRENCIES.stream()
                .map(code -> new Option(code, code + " – " + Currency.getInstance(code).getDisplayName(Locale.ENGLISH)))
                .collect(Collectors.toUnmodifiableList());
        this.languages = LANGUAGES.stream()
                .map(code -> new Option(code, Locale.of(code).getDisplayLanguage(Locale.ENGLISH)))
                .collect(Collectors.toUnmodifiableList());
    }

    public List<Option> countries() { return countries; }
    public List<Option> currencies() { return currencies; }
    public List<Option> languages() { return languages; }

    public List<Option> residenceStatuses() { return of(Enums.ResidenceStatus.values()); }
    public List<Option> tripPurposes() { return of(Enums.TripPurpose.values()); }
    public List<Option> ageGroups() { return of(Enums.AgeGroup.values()); }
    public List<Option> budgetScopes() { return of(Enums.BudgetScope.values()); }
    public List<Option> budgetItems() { return of(Enums.BudgetItem.values()); }
    public List<Option> dietTags() { return of(Enums.DietTag.values()); }
    public List<Option> paces() { return of(Enums.Pace.values()); }
    public List<Option> travelStyles() { return of(Enums.TravelStyle.values()); }
    public List<Option> accommodationTypes() { return of(Enums.AccommodationType.values()); }
    public List<Option> mustHaves() { return of(Enums.MustHave.values()); }
    public List<Option> cabinClasses() { return of(Enums.CabinClass.values()); }

    private static List<Option> of(Enum<?>[] values) {
        return Arrays.stream(values)
                .map(e -> new Option(e.name(), Fmt.humanize(e.name())))
                .collect(Collectors.toUnmodifiableList());
    }
}
