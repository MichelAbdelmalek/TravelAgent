package com.travelagent.web.contract;

import java.math.BigDecimal;
import java.util.List;
import java.util.Map;

/**
 * Result of a plan as returned by the agent service. Dates and timestamps are kept as ISO strings so that a
 * single malformed value from the model can never break rendering of the whole plan. Every list may be
 * null; templates and exporters must tolerate that.
 */
public record PlanResult(
        String contractVersion,
        String jobId,
        String generatedAt,
        String status,
        Map<String, String> sectionStatus,
        Map<String, String> dataSources,
        String disclaimer,
        Usage usage,
        Overview overview,
        VisaSection visa,
        FlightSection flights,
        HotelSection hotels,
        ItinerarySection itinerary,
        DiningSection dining,
        BudgetSection budget,
        EssentialsSection essentials,
        ChecklistSection checklist,
        List<Source> sources) {

    // ---------- common ----------

    public record Usage(
            Long inputTokens,
            Long outputTokens,
            Integer webSearches,
            Integer webFetches,
            BigDecimal estimatedCostUsd) {
    }

    public record Source(String url, String title, String domain, String trust, String accessedAt) {
    }

    // ---------- overview ----------

    public record Overview(
            String title,
            String summary,
            ResolvedDates resolvedDates,
            List<CityPlan> cityPlan,
            List<String> highlights,
            List<Warning> warnings) {
    }

    public record ResolvedDates(
            String startDate,
            String endDate,
            Integer nights,
            String rationale,
            List<DateAlternative> alternatives) {
    }

    public record DateAlternative(String startDate, String endDate, String note) {
    }

    public record CityPlan(String city, String country, String checkIn, String checkOut, Integer nights) {
    }

    public record Warning(String severity, String code, String message, List<String> travelerRefs) {
    }

    // ---------- visa ----------
    // Contract 1.3 added the provenance, checklist, timeline, tips and funds fields. Every new field is
    // optional: absent in 1.0-1.2 payloads. New list fields are normalised to empty lists, enum-like Strings
    // keep a safe default, and nested records may be null.

    private static <T> List<T> nz(List<T> l) {
        return l == null ? List.of() : l;
    }

    /** Provenance of one visa fact (server-set). {@code origin} is CURATED, FETCHED, DATASET, RULE, PLAN, SEARCH or AI_EXPLANATION. */
    public record FactRef(
            String origin,
            String sourceId,
            Source source,
            String lastChecked,
            String confidence,
            Boolean stale) {
    }

    public record NationalityEntry(String nationality, String requirement, Integer maxStayDays, FactRef fact) {
    }

    public record VisaSection(
            String destinationCountry,
            String residenceCountry,
            String summary,
            List<TravelerVisa> perTraveler,
            VisaApplication application,
            List<VisaStep> steps,
            ProcessingTime processingTime,
            List<VisaFee> fees,
            List<RequiredDocument> documents,
            List<Source> sources,
            String confidence,
            String disclaimer,
            // ---- 1.3 ----
            EntryDataInfo entryData,
            List<VisaTimelineItem> timeline,
            List<VisaTip> tips,
            FundsCheck fundsCheck,
            List<OfficialItem> extraOfficialItems,
            String explanation,
            String contentOrigin,
            String kbVersion) {
        public VisaSection {
            timeline = nz(timeline);
            tips = nz(tips);
            extraOfficialItems = nz(extraOfficialItems);
        }
    }

    public record TravelerVisa(
            String travelerRef,
            String requirement,
            String visaType,
            String maxStay,
            String basis,
            String passportValidityRule,
            Boolean passportValidityOk,
            String notes,
            String confidence,
            // ---- 1.3 ----
            FactRef fact,
            List<NationalityEntry> byNationality,
            String bestNationality,
            Integer maxStayDays,
            String checklistKind,
            Link checkerLink) {
        public TravelerVisa {
            byNationality = nz(byNationality);
            checklistKind = checklistKind == null ? "UNKNOWN" : checklistKind;
        }
    }

    public record VisaApplication(
            String channel,
            String providerName,
            String jurisdictionNote,
            Link officialInfoLink,
            Link applicationFormLink,
            Link appointmentLink,
            List<VisaCenter> centers,
            // ---- 1.3 ----
            List<Link> candidates,
            Boolean channelConfirmed) {
        public VisaApplication {
            candidates = nz(candidates);
        }
    }

    public record VisaCenter(String city, String address, Link link) {
    }

    public record VisaStep(Integer order, String title, String detail, Link link, String kind, FactRef fact) {
        public VisaStep {
            kind = kind == null ? "OTHER" : kind;
        }
    }

    public record ProcessingTime(
            Integer typicalDaysMin,
            Integer typicalDaysMax,
            Integer applyEarliestDaysBefore,
            Integer applyLatestDaysBefore,
            String note,
            FactRef fact) {
    }

    public record VisaFee(
            String label,
            Money fee,
            String per,
            List<String> appliesTo,
            String note,
            Source source,
            // ---- 1.3 ----
            FactRef fact,
            String amountKind) {
        public VisaFee {
            amountKind = amountKind == null ? "OFFICIAL" : amountKind;
        }
    }

    /** {@code status} (REQUIRED, LIKELY, OPTIONAL, VERIFY) may be null for 1.0-1.2 payloads; then {@code required} applies. */
    public record RequiredDocument(
            String name,
            Boolean required,
            List<String> appliesTo,
            String detail,
            String tips,
            // ---- 1.3 ----
            String id,
            String group,
            String status,
            List<String> prepareTips,
            FactRef fact) {
        public RequiredDocument {
            group = group == null ? "OTHER" : group;
            prepareTips = nz(prepareTips);
        }
    }

    public record VisaTimelineItem(String id, String date, String label, String kind, Boolean overdue, FactRef fact) {
    }

    public record VisaTip(
            String id,
            String title,
            String text,
            List<String> travelerRefs,
            List<Link> links,
            FactRef fact) {
        public VisaTip {
            travelerRefs = nz(travelerRefs);
            links = nz(links);
        }
    }

    public record FundsCheck(
            Money planBudget,
            Money perPersonPerDay,
            Money planEstimate,
            Money reference,
            String status,
            FactRef fact) {
    }

    public record OfficialItem(String text, FactRef fact) {
    }

    public record EntryDataInfo(
            String sourceLabel,
            String licence,
            String dataDate,
            Boolean stale,
            Boolean upstreamTermsVerified,
            Link attributionLink) {
    }

    // ---------- flights ----------

    public record FlightSection(
            String dataSource,
            FlightSearchParams searchParams,
            List<FlightOption> options,
            List<Link> searchLinks,
            List<String> tips,
            FlightPicks picks,
            String picksSummary,
            List<Link> airlineLinks,
            FlightResearch research,
            FlightScoring scoring,
            RouteFacts routeFacts) {
    }

    public record FlightPicks(String cheapestId, String bestValueId, String mostComfortableId) {
    }

    public record FlightResearch(
            Integer searchesRun,
            Integer pagesChecked,
            Integer observations,
            String generatedAt,
            String note) {
    }

    public record FlightScoring(String version, BigDecimal wPrice, BigDecimal wComfort, BigDecimal wDuration) {
    }

    public record RouteFacts(
            Integer distanceKm,
            Integer nonstopEstimateMinutes,
            List<String> nonstopCarriers,
            String attribution) {
    }

    /** One observed price. Server-built; context is untrusted text and must be escaped on render. */
    public record PriceObservation(
            Money amount,
            Money amountConverted,
            String tripKind,
            String scope,
            Source source,
            String extraction,
            String context,
            Boolean outlier) {
    }

    public record FlightSearchParams(
            String originIata,
            String destinationIata,
            String returnOriginIata,
            String departDate,
            String returnDate,
            Integer adults,
            Integer children,
            Integer infants,
            String cabinClass,
            String tripType) {
    }

    public record FlightOption(
            String id,
            String label,
            Money price,
            String priceScope,
            Integer totalDurationMinutes,
            Integer stops,
            List<FlightSegment> outbound,
            List<FlightSegment> inbound,
            List<Link> bookingLinks,
            String notes,
            Boolean priceIsIndicative,
            String kind,
            List<String> carriers,
            List<String> viaIata,
            Boolean durationIsEstimated,
            Integer longestLayoverMinutes,
            Boolean overnightLayover,
            Boolean redEye,
            Boolean selfTransfer,
            Boolean airportChange,
            Integer checkedBagsIncluded,
            Boolean cabinBagIncluded,
            List<String> labels,
            String priceBasis,
            Money priceLow,
            Money priceHigh,
            List<PriceObservation> priceObservations,
            Integer priceScore,
            Integer durationScore,
            Integer comfortScore,
            Integer valueScore,
            String comfortConfidence,
            List<String> reasons,
            List<String> missing,
            List<String> violatesPrefs) {
    }

    public record FlightSegment(
            String carrierCode,
            String carrierName,
            String flightNumber,
            String fromIata,
            String toIata,
            String departAtLocal,
            String arriveAtLocal,
            Integer durationMinutes) {
    }

    // ---------- hotels ----------

    public record HotelSection(String dataSource, List<CityStay> cityStays, String contentOrigin) {
    }

    public record CityStay(
            String city,
            String checkIn,
            String checkOut,
            Integer nights,
            List<HotelRecommendation> recommendations,
            List<Link> searchLinks) {
    }

    public record HotelRecommendation(
            String id,
            String name,
            Integer stars,
            String type,
            String neighborhood,
            Money pricePerNight,
            Money totalPrice,
            Boolean priceIsIndicative,
            BigDecimal rating,
            String why,
            List<String> amenities,
            Boolean withinBudget,
            List<Link> links,
            Link mapLink,
            Boolean aiGenerated,
            List<Link> verifyLinks) {
    }

    // ---------- itinerary ----------

    public record ItinerarySection(
            List<ItineraryDay> days,
            Money localTransportDailyEstimate,
            List<String> localTransportTips,
            String attribution,
            String contentOrigin) {
    }

    public record ItineraryDay(
            Integer dayNumber,
            String date,
            String city,
            String theme,
            List<ItineraryItem> items,
            List<String> restaurantIds) {
    }

    public record ItineraryItem(
            String id,
            String timeOfDay,
            String startTime,
            String title,
            String description,
            PlaceRef place,
            String openingHoursHint,
            Integer durationMinutes,
            Money estimatedCost,
            Link bookingLink,
            String accessibilityNote,
            TransportLeg transportToNext,
            Boolean aiGenerated,
            List<Link> verifyLinks) {
    }

    public record PlaceRef(String name, String address, String placeId, Link mapLink) {
    }

    public record TransportLeg(String mode, Integer durationMinutes, String note, Link directionsLink) {
    }

    // ---------- dining ----------

    public record DiningSection(
            String dietSummary,
            List<Restaurant> restaurants,
            Money dailyFoodCostPerPerson,
            List<Phrase> phrases,
            List<String> tips,
            String attribution,
            String contentOrigin) {
    }

    public record Restaurant(
            String id,
            String name,
            String city,
            String neighborhood,
            String cuisine,
            List<String> dietTags,
            String dietConfidence,
            String priceLevel,
            BigDecimal rating,
            String address,
            Link mapLink,
            Link website,
            String source,
            String notes,
            Boolean aiGenerated,
            List<Link> verifyLinks) {
    }

    public record Phrase(String language, String phrase, String translation) {
    }

    // ---------- budget ----------

    public record BudgetSection(
            String currency,
            UserBudget userBudget,
            Integer travelersCount,
            List<BudgetLine> lines,
            Money totalEstimated,
            Money totalInScope,
            Money budgetTotal,
            Money difference,
            String status,
            List<FxRate> fxRatesUsed,
            List<String> savingsTips,
            List<String> notEstimated) {
    }

    public record UserBudget(BigDecimal amount, String currency, String scope, List<String> covers) {
    }

    public record BudgetLine(String category, String description, Money amount, String basis, Boolean inScope, String estimateKind) {
    }

    public record FxRate(String from, String to, BigDecimal rate, String asOf, String source) {
    }

    // ---------- essentials ----------

    public record EssentialsSection(
            Insurance insurance,
            Connectivity connectivity,
            MoneyInfo money,
            Health health,
            Safety safety,
            Weather weather,
            Power power,
            List<String> customsEtiquette,
            List<EmergencyNumber> emergencyNumbers,
            List<String> languageTips,
            List<String> otherEntryRequirements,
            List<Source> sources) {
    }

    public record Insurance(Boolean requiredForVisa, String minCoverage, String notes, List<Link> links) {
    }

    public record Connectivity(List<ConnectivityOption> options) {
    }

    public record ConnectivityOption(String type, String providerHint, Money approxCost, String notes) {
    }

    public record MoneyInfo(String localCurrency, String cashVsCard, String atmTips, String tipping) {
    }

    public record Health(List<String> vaccinations, String notes, List<Link> links) {
    }

    public record Safety(String advisorySummary, List<String> commonScams, List<Link> links) {
    }

    public record Weather(String summary, BigDecimal avgHighC, BigDecimal avgLowC, String rainNote) {
    }

    public record Power(
            List<String> plugTypes,
            String voltage,
            Integer frequencyHz,
            Boolean adapterNeededFromResidence) {
    }

    public record EmergencyNumber(String service, String number) {
    }

    // ---------- checklist ----------

    public record ChecklistSection(
            List<TimelineItem> timeline,
            List<PackingCategory> packingList,
            List<String> documentsToCarry) {
    }

    public record TimelineItem(
            String dueDate,
            String relative,
            String task,
            String category,
            List<String> travelerRefs,
            Link link) {
    }

    public record PackingCategory(String category, List<String> items) {
    }
}
