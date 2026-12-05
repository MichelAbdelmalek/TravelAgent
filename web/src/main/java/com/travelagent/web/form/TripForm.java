package com.travelagent.web.form;

import com.travelagent.web.form.Enums.AccommodationType;
import com.travelagent.web.form.Enums.AgeGroup;
import com.travelagent.web.form.Enums.BudgetItem;
import com.travelagent.web.form.Enums.BudgetScope;
import com.travelagent.web.form.Enums.CabinClass;
import com.travelagent.web.form.Enums.DatesMode;
import com.travelagent.web.form.Enums.DietTag;
import com.travelagent.web.form.Enums.MustHave;
import com.travelagent.web.form.Enums.Pace;
import com.travelagent.web.form.Enums.ResidenceStatus;
import com.travelagent.web.form.Enums.TravelStyle;
import com.travelagent.web.form.Enums.TripPurpose;
import com.travelagent.web.form.validation.Iso2Country;
import com.travelagent.web.form.validation.Iso4217Currency;
import com.travelagent.web.form.validation.NoControlChars;
import com.travelagent.web.form.validation.ValidTraveler;
import com.travelagent.web.form.validation.ValidTripDates;
import jakarta.validation.Valid;
import jakarta.validation.constraints.AssertTrue;
import jakarta.validation.constraints.DecimalMax;
import jakarta.validation.constraints.Digits;
import jakarta.validation.constraints.Future;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotEmpty;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Past;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Positive;
import jakarta.validation.constraints.Size;
import java.math.BigDecimal;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.EnumSet;
import java.util.List;
import java.util.Set;
import org.springframework.format.annotation.DateTimeFormat;

/**
 * The single wizard form. Plain JavaBeans (getters/setters) so that Spring data binding and Thymeleaf work
 * with indexed paths such as {@code travelers[0].priorVisas[1].country}. There is intentionally no
 * passport-number field.
 */
public class TripForm {

    public static final int MAX_TRAVELERS = 9;

    @Valid
    @Size(min = 1, max = MAX_TRAVELERS, message = "Between 1 and 9 travelers are supported")
    private List<TravelerForm> travelers = new ArrayList<>(List.of(new TravelerForm()));

    @NotBlank(message = "Please choose your country of residence")
    @Iso2Country
    private String residenceCountry;
    @NotNull(message = "Please choose your residence status")
    private ResidenceStatus residenceStatus;
    @Size(max = 120)
    @NoControlChars
    private String permitType;
    @DateTimeFormat(iso = DateTimeFormat.ISO.DATE)
    private LocalDate permitExpiry;
    @Size(max = 80)
    @NoControlChars
    private String residenceCity;

    @NotBlank(message = "Please enter the city you depart from")
    @Size(max = 80)
    @NoControlChars
    private String originCity;
    @Pattern(regexp = "^[A-Za-z]{3}$|^$", message = "Airport code must be 3 letters (for example DXB)")
    private String originAirport;
    @NotBlank(message = "Please choose a destination country")
    @Iso2Country
    private String destinationCountry;
    @Size(max = 300)
    @NoControlChars
    private String destinationCities;
    @NotNull(message = "Please choose the purpose of the trip")
    private TripPurpose tripPurpose = TripPurpose.TOURISM;

    @Valid
    @NotNull
    @ValidTripDates
    private DatesForm dates = new DatesForm();
    @Valid
    @NotNull
    private BudgetForm budget = new BudgetForm();
    @Valid
    @NotNull
    private DietForm diet = new DietForm();
    @Valid
    @NotNull
    private PreferencesForm preferences = new PreferencesForm();

    @AssertTrue(message = "Please confirm that you agree to the AI processing of your trip details")
    private boolean consentAiProcessing;
    @AssertTrue(message = "Please confirm that you understand the disclaimer")
    private boolean acknowledgeDisclaimer;

    public static TripForm empty() {
        return new TripForm();
    }

    public List<TravelerForm> getTravelers() { return travelers; }
    public void setTravelers(List<TravelerForm> travelers) { this.travelers = travelers; }
    public String getResidenceCountry() { return residenceCountry; }
    public void setResidenceCountry(String v) { this.residenceCountry = v; }
    public ResidenceStatus getResidenceStatus() { return residenceStatus; }
    public void setResidenceStatus(ResidenceStatus v) { this.residenceStatus = v; }
    public String getPermitType() { return permitType; }
    public void setPermitType(String v) { this.permitType = v; }
    public LocalDate getPermitExpiry() { return permitExpiry; }
    public void setPermitExpiry(LocalDate v) { this.permitExpiry = v; }
    public String getResidenceCity() { return residenceCity; }
    public void setResidenceCity(String v) { this.residenceCity = v; }
    public String getOriginCity() { return originCity; }
    public void setOriginCity(String v) { this.originCity = v; }
    public String getOriginAirport() { return originAirport; }
    public void setOriginAirport(String v) { this.originAirport = v; }
    public String getDestinationCountry() { return destinationCountry; }
    public void setDestinationCountry(String v) { this.destinationCountry = v; }
    public String getDestinationCities() { return destinationCities; }
    public void setDestinationCities(String v) { this.destinationCities = v; }
    public TripPurpose getTripPurpose() { return tripPurpose; }
    public void setTripPurpose(TripPurpose v) { this.tripPurpose = v; }
    public DatesForm getDates() { return dates; }
    public void setDates(DatesForm v) { this.dates = v; }
    public BudgetForm getBudget() { return budget; }
    public void setBudget(BudgetForm v) { this.budget = v; }
    public DietForm getDiet() { return diet; }
    public void setDiet(DietForm v) { this.diet = v; }
    public PreferencesForm getPreferences() { return preferences; }
    public void setPreferences(PreferencesForm v) { this.preferences = v; }
    public boolean isConsentAiProcessing() { return consentAiProcessing; }
    public void setConsentAiProcessing(boolean v) { this.consentAiProcessing = v; }
    public boolean isAcknowledgeDisclaimer() { return acknowledgeDisclaimer; }
    public void setAcknowledgeDisclaimer(boolean v) { this.acknowledgeDisclaimer = v; }

    // ------------------------------------------------------------------

    @ValidTraveler
    public static class TravelerForm {
        @NotBlank(message = "Please enter the traveler's name")
        @Size(max = 100)
        @Pattern(regexp = "^[\\p{L}\\p{M} .'-]+$", message = "Names may contain letters, spaces, dots, apostrophes and hyphens")
        private String fullName;
        /** Up to three slots (three selects in the UI); blank entries are ignored. */
        @Size(max = 3, message = "At most three nationalities")
        private List<@Iso2Country String> nationalities = new ArrayList<>();
        @Past(message = "Date of birth must be in the past")
        @DateTimeFormat(iso = DateTimeFormat.ISO.DATE)
        private LocalDate dateOfBirth;
        private AgeGroup ageGroup;
        private Integer childAge;
        @NotNull(message = "Please enter the passport expiry date")
        @Future(message = "The passport must not be expired")
        @DateTimeFormat(iso = DateTimeFormat.ISO.DATE)
        private LocalDate passportExpiry;
        @Valid
        @Size(max = 5, message = "At most five prior visas per traveler")
        private List<PriorVisaForm> priorVisas = new ArrayList<>();

        public String getFullName() { return fullName; }
        public void setFullName(String v) { this.fullName = v; }
        public List<String> getNationalities() { return nationalities; }
        public void setNationalities(List<String> v) { this.nationalities = v; }
        public LocalDate getDateOfBirth() { return dateOfBirth; }
        public void setDateOfBirth(LocalDate v) { this.dateOfBirth = v; }
        public AgeGroup getAgeGroup() { return ageGroup; }
        public void setAgeGroup(AgeGroup v) { this.ageGroup = v; }
        public Integer getChildAge() { return childAge; }
        public void setChildAge(Integer v) { this.childAge = v; }
        public LocalDate getPassportExpiry() { return passportExpiry; }
        public void setPassportExpiry(LocalDate v) { this.passportExpiry = v; }
        public List<PriorVisaForm> getPriorVisas() { return priorVisas; }
        public void setPriorVisas(List<PriorVisaForm> v) { this.priorVisas = v; }

        /** Nationality at a slot, for templates. */
        public String nationalityAt(int i) {
            return nationalities != null && i >= 0 && i < nationalities.size() ? nationalities.get(i) : null;
        }
    }

    public static class PriorVisaForm {
        @Iso2Country
        private String country;
        @Size(max = 100)
        @NoControlChars
        private String visaType;
        private Integer issuedYear;
        private boolean refused;

        public String getCountry() { return country; }
        public void setCountry(String v) { this.country = v; }
        public String getVisaType() { return visaType; }
        public void setVisaType(String v) { this.visaType = v; }
        public Integer getIssuedYear() { return issuedYear; }
        public void setIssuedYear(Integer v) { this.issuedYear = v; }
        public boolean isRefused() { return refused; }
        public void setRefused(boolean v) { this.refused = v; }

        /** True for an untouched row (ignored by validation and mapping). */
        public boolean empty() {
            return (country == null || country.isBlank())
                    && (visaType == null || visaType.isBlank())
                    && issuedYear == null && !refused;
        }
    }

    public static class DatesForm {
        private DatesMode mode = DatesMode.EXACT;
        @DateTimeFormat(iso = DateTimeFormat.ISO.DATE)
        private LocalDate startDate;
        @DateTimeFormat(iso = DateTimeFormat.ISO.DATE)
        private LocalDate endDate;
        @DateTimeFormat(iso = DateTimeFormat.ISO.DATE)
        private LocalDate windowStart;
        @DateTimeFormat(iso = DateTimeFormat.ISO.DATE)
        private LocalDate windowEnd;
        @Min(1)
        @Max(60)
        private Integer lengthDays;
        @Min(0)
        @Max(7)
        private Integer flexDays = 0;
        /** Contract 1.9, optional: days the traveller already planned (EXACT mode only, at most 10, a blank entry is ignored). */
        @DateTimeFormat(iso = DateTimeFormat.ISO.DATE)
        private List<LocalDate> skipDates = new ArrayList<>();

        public List<LocalDate> getSkipDates() { return skipDates; }
        public void setSkipDates(List<LocalDate> v) { this.skipDates = v == null ? new ArrayList<>() : v; }
        public DatesMode getMode() { return mode; }
        public void setMode(DatesMode v) { this.mode = v == null ? DatesMode.EXACT : v; }
        public LocalDate getStartDate() { return startDate; }
        public void setStartDate(LocalDate v) { this.startDate = v; }
        public LocalDate getEndDate() { return endDate; }
        public void setEndDate(LocalDate v) { this.endDate = v; }
        public LocalDate getWindowStart() { return windowStart; }
        public void setWindowStart(LocalDate v) { this.windowStart = v; }
        public LocalDate getWindowEnd() { return windowEnd; }
        public void setWindowEnd(LocalDate v) { this.windowEnd = v; }
        public Integer getLengthDays() { return lengthDays; }
        public void setLengthDays(Integer v) { this.lengthDays = v; }
        public Integer getFlexDays() { return flexDays; }
        public void setFlexDays(Integer v) { this.flexDays = v; }
    }

    public static class BudgetForm {
        @NotNull(message = "Please enter your budget")
        @Positive(message = "The budget must be greater than zero")
        @Digits(integer = 8, fraction = 2, message = "Please enter a valid amount")
        @DecimalMax(value = "10000000", message = "The budget is too large")
        private BigDecimal amount;
        @NotBlank(message = "Please choose a currency")
        @Iso4217Currency
        private String currency = "USD";
        @NotNull
        private BudgetScope scope = BudgetScope.TOTAL;
        @NotEmpty(message = "Please select at least one thing the budget covers")
        private Set<BudgetItem> covers = EnumSet.of(BudgetItem.FLIGHTS, BudgetItem.ACCOMMODATION,
                BudgetItem.FOOD, BudgetItem.ACTIVITIES, BudgetItem.LOCAL_TRANSPORT);

        public BigDecimal getAmount() { return amount; }
        public void setAmount(BigDecimal v) { this.amount = v; }
        public String getCurrency() { return currency; }
        public void setCurrency(String v) { this.currency = v; }
        public BudgetScope getScope() { return scope; }
        public void setScope(BudgetScope v) { this.scope = v; }
        public Set<BudgetItem> getCovers() { return covers; }
        public void setCovers(Set<BudgetItem> v) { this.covers = v; }
    }

    public static class DietForm {
        private Set<DietTag> tags = EnumSet.noneOf(DietTag.class);
        @Size(max = 200)
        @NoControlChars
        private String allergies;
        @Size(max = 500)
        @NoControlChars
        private String notes;

        public Set<DietTag> getTags() { return tags; }
        public void setTags(Set<DietTag> v) { this.tags = v; }
        public String getAllergies() { return allergies; }
        public void setAllergies(String v) { this.allergies = v; }
        public String getNotes() { return notes; }
        public void setNotes(String v) { this.notes = v; }
    }

    public static class PreferencesForm {
        @NotNull
        private Pace pace = Pace.BALANCED;
        private Set<TravelStyle> travelStyles = EnumSet.noneOf(TravelStyle.class);
        @Size(max = 300)
        @NoControlChars
        private String interests;
        @Valid
        private AccommodationPrefsForm accommodation = new AccommodationPrefsForm();
        @Valid
        private FlightPrefsForm flights = new FlightPrefsForm();
        @Valid
        private AccessibilityForm accessibility = new AccessibilityForm();
        @Pattern(regexp = "^[a-z]{2}$", message = "Please choose a language")
        private String outputLanguage = "en";
        @Size(max = 500)
        @NoControlChars
        private String notes;

        public Pace getPace() { return pace; }
        public void setPace(Pace v) { this.pace = v; }
        public Set<TravelStyle> getTravelStyles() { return travelStyles; }
        public void setTravelStyles(Set<TravelStyle> v) { this.travelStyles = v; }
        public String getInterests() { return interests; }
        public void setInterests(String v) { this.interests = v; }
        public AccommodationPrefsForm getAccommodation() { return accommodation; }
        public void setAccommodation(AccommodationPrefsForm v) { this.accommodation = v; }
        public FlightPrefsForm getFlights() { return flights; }
        public void setFlights(FlightPrefsForm v) { this.flights = v; }
        public AccessibilityForm getAccessibility() { return accessibility; }
        public void setAccessibility(AccessibilityForm v) { this.accessibility = v; }
        public String getOutputLanguage() { return outputLanguage; }
        public void setOutputLanguage(String v) { this.outputLanguage = v; }
        public String getNotes() { return notes; }
        public void setNotes(String v) { this.notes = v; }
    }

    public static class AccommodationPrefsForm {
        @Min(1)
        @Max(5)
        private Integer minStars;
        @Min(1)
        @Max(5)
        private Integer maxStars;
        private Set<AccommodationType> types = EnumSet.noneOf(AccommodationType.class);
        @Min(1)
        @Max(5)
        private Integer rooms = 1;
        private Set<MustHave> mustHave = EnumSet.noneOf(MustHave.class);
        /** Contract 1.9, optional: the stay is already arranged (no hotel search, no accommodation cost). */
        private boolean arranged;

        public boolean isArranged() { return arranged; }
        public void setArranged(boolean v) { this.arranged = v; }

        @AssertTrue(message = "Minimum stars cannot be higher than maximum stars")
        public boolean isStarRangeValid() {
            return minStars == null || maxStars == null || minStars <= maxStars;
        }

        public Integer getMinStars() { return minStars; }
        public void setMinStars(Integer v) { this.minStars = v; }
        public Integer getMaxStars() { return maxStars; }
        public void setMaxStars(Integer v) { this.maxStars = v; }
        public Set<AccommodationType> getTypes() { return types; }
        public void setTypes(Set<AccommodationType> v) { this.types = v; }
        public Integer getRooms() { return rooms; }
        public void setRooms(Integer v) { this.rooms = v; }
        public Set<MustHave> getMustHave() { return mustHave; }
        public void setMustHave(Set<MustHave> v) { this.mustHave = v; }
    }

    public static class FlightPrefsForm {
        @NotNull
        private CabinClass cabinClass = CabinClass.ECONOMY;
        @Min(0)
        @Max(3)
        private Integer maxStops;
        @Pattern(regexp = "^$|^[A-Za-z0-9]{2}(,\\s*[A-Za-z0-9]{2}){0,4}$", message = "Use up to five 2-character airline codes, separated by commas")
        private String preferredAirlines;
        private boolean avoidOvernight;
        @Min(0)
        @Max(3)
        private Integer checkedBags = 1;

        public CabinClass getCabinClass() { return cabinClass; }
        public void setCabinClass(CabinClass v) { this.cabinClass = v; }
        public Integer getMaxStops() { return maxStops; }
        public void setMaxStops(Integer v) { this.maxStops = v; }
        public String getPreferredAirlines() { return preferredAirlines; }
        public void setPreferredAirlines(String v) { this.preferredAirlines = v; }
        public boolean isAvoidOvernight() { return avoidOvernight; }
        public void setAvoidOvernight(boolean v) { this.avoidOvernight = v; }
        public Integer getCheckedBags() { return checkedBags; }
        public void setCheckedBags(Integer v) { this.checkedBags = v; }
    }

    public static class AccessibilityForm {
        private boolean wheelchair;
        private boolean limitedWalking;
        private boolean stepFreeRequired;
        @Size(max = 300)
        @NoControlChars
        private String notes;

        public boolean isWheelchair() { return wheelchair; }
        public void setWheelchair(boolean v) { this.wheelchair = v; }
        public boolean isLimitedWalking() { return limitedWalking; }
        public void setLimitedWalking(boolean v) { this.limitedWalking = v; }
        public boolean isStepFreeRequired() { return stepFreeRequired; }
        public void setStepFreeRequired(boolean v) { this.stepFreeRequired = v; }
        public String getNotes() { return notes; }
        public void setNotes(String v) { this.notes = v; }
    }
}
