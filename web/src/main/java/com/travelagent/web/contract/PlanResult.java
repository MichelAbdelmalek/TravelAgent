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
        List<Source> sources,
        // ---- 1.21 ----
        String basedOnJobId,
        // ---- 1.23 ----
        PlacesToVisitSection placesToVisit) {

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
            Boolean stale,
            // ---- 1.4 ----
            String sourceKind,
            String method,
            String quote,
            Boolean draft,
            // ---- 1.14 ----
            Boolean viaPaste) {
    }

    // ---- contract 1.4 (research): all optional, absent in 1.0-1.3 payloads ----

    public record ProvenanceSummary(
            Integer officialToday,
            Integer curated,
            Integer researchedOfficial,
            Integer researchedSecondary,
            Integer draft) {
    }

    public record EntryResearchInfo(String nationality, String destination, String outcome,
            // ---- 1.8 ----
            String reason,
            // ---- 1.11 ----
            String checkedOn,
            Source source,
            Link startLink) {
    }

    /** Contract 1.11: one sourced fact about where and how to apply. Text only, never a number. */
    public record ApplicationFact(String kind, String text, Link link, Source source, String checkedOn, String origin) {
    }

    /** Server-side place check. {@code status} is VERIFIED, NOT_FOUND, UNCHECKED or DISTRICT (1.7). */
    public record PlaceVerification(
            String status,
            String checkedOn,
            List<Source> sources,
            Link osmLink,
            String matchedName,
            List<String> dietEvidence,
            Double lat,
            Double lon,
            // ---- 1.6 ----
            String osmClass) {
        public PlaceVerification {
            sources = nz(sources);
            dietEvidence = nz(dietEvidence);
        }
    }

    public record MenuDish(String name, List<String> fits, String quote) {
    }

    public record RestaurantMenu(
            Source source,
            List<MenuDish> dishes,
            List<String> mentions,
            Money priceMin,
            Money priceMax,
            String method) {
        public RestaurantMenu {
            dishes = nz(dishes);
            mentions = nz(mentions);
        }
    }

    public record ReviewPoint(String text, String quote, Source source) {
    }

    public record DayMeal(String slot, String restaurantId, Integer walkMinutes, String nearItemId) {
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
            String kbVersion,
            // ---- 1.4 ----
            ProvenanceSummary provenanceSummary,
            List<EntryResearchInfo> entryResearch) {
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
            Boolean channelConfirmed,
            // ---- 1.5 ----
            String channelOrigin,
            String channelQuote,
            String channelCheckedOn,
            // ---- 1.11 ----
            List<ApplicationFact> facts,
            List<String> unknownFacts) {
        public VisaApplication {
            candidates = nz(candidates);
            facts = nz(facts);
            unknownFacts = nz(unknownFacts);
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
            FactRef fact,
            // ---- 1.5 ----
            FundsDailyRule dailyRule) {
    }

    /** 1.5. A curated, sourced per-person daily funds rule. */
    public record FundsDailyRule(Money amount, String per, Source source, String lastChecked) {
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
            RouteFacts routeFacts,
            // ---- 1.6 ----
            String openJawSuggestion,
            // ---- 1.12 ----
            List<RouteInfoItem> routeInfo,
            List<AirportComparisonRow> airportComparison,
            // ---- 1.17 ----
            List<FarePick> farePicks,
            FareSearch fareSearch,
            // ---- 1.19 ----
            List<FlightChoice> flightChoices,
            FlightNotice flightNotice,
            // ---- 1.21 ----
            String chosenFlightId) {
    }

    /** 1.19: one fare pick tied to the airport it departs from. */
    public record FlightChoice(String airportIata, String airportCity, FarePick pick, List<String> rankReasons,
            // ---- 1.20 (boxed: a missing key is null, read as false) ----
            Boolean datesDiffer) {
    }

    /** 1.19: one notice about the airport search. */
    public record FlightNotice(String code, String text) {
    }

    /** 1.17: one direction of a fare pick. A field the source does not state is null or empty. */
    public record FareLeg(
            String fromIata, String toIata, String departAtLocal, String arriveAtLocal, Integer stops,
            List<String> viaIata, List<String> carriers, List<String> carrierNames, List<String> flightNumbers,
            Integer durationMinutes) {
    }

    /** 1.17: one fare pick. A cached price is OBSERVED_UNVERIFIED and never a quote. */
    public record FarePick(
            String id, List<String> labels, String source, String priceBasis, Money pricePerPerson,
            Money priceTotal, Money priceConverted, FareLeg outbound, FareLeg inbound,
            Integer checkedBagsIncluded, Boolean cabinBagIncluded, String seenAt, String expiresAt,
            Link bookLink, Boolean bookViaAgent) {
    }

    public record FareSkip(String source, String reason) {
    }

    public record FareSearch(List<String> asked, List<String> answered, List<FareSkip> skipped, String generatedAt) {
    }

    /** 1.12: route information from an airline's own page or snippet. Not a fare or a schedule. */
    public record RouteInfoItem(
            String kind, String carrier, String airportIata, String viaIata, Source source, String accessedAt,
            String originKind) {
    }

    public record AirportComparisonRow(
            String iata, String name, Integer rankInList, Money low, Money median, Integer observationCount,
            Boolean nonstopStated, List<String> sourceDomains) {
    }

    public record ResearchSkip(String domain, String reason) {
    }

    public record FlightPicks(String cheapestId, String bestValueId, String mostComfortableId) {
    }

    public record FlightResearch(
            Integer searchesRun,
            Integer pagesChecked,
            Integer observations,
            String generatedAt,
            String note,
            // ---- 1.12 ----
            List<ResearchSkip> skipped,
            Boolean cached,
            Boolean degraded) {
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
            Boolean outlier,
            // ---- 1.5 ----
            String dateEvidence,
            // ---- 1.12 ----
            List<String> carriers,
            Integer stops,
            List<String> viaIata,
            Integer durationMinutes,
            String departTime,
            String arriveTime,
            Boolean arriveNextDay,
            String bags,
            Boolean scopeStated,
            String travelDatesText,
            FxRate fx) {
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
            Money priceMaxSeen,
            Money priceFigure,
            List<PriceObservation> priceObservations,
            Integer priceScore,
            Integer durationScore,
            Integer comfortScore,
            Integer valueScore,
            String comfortConfidence,
            List<String> reasons,
            List<String> missing,
            List<String> violatesPrefs,
            // ---- 1.6 ----
            String figureBasis,
            Integer returnStops,
            // ---- 1.8 ----
            Money figureLow,
            // ---- 1.12 ----
            String stopsBasis,
            Money priceMedian,
            Integer observationCount,
            String arrivalIata,
            String departureIata) {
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
            List<Link> searchLinks,
            // ---- 1.6 ----
            String coverageNote,
            // ---- 1.23 ----
            List<HotelRecommendation> googleHotels) {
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
            List<Link> verifyLinks,
            PlaceVerification verification,
            // ---- 1.23 ----
            GooglePlaceFacts google) {
    }

    // ---------- itinerary ----------

    public record ItinerarySection(
            List<ItineraryDay> days,
            Money localTransportDailyEstimate,
            List<String> localTransportTips,
            String attribution,
            String contentOrigin,
            // ---- 1.5 ----
            List<String> interestTags) {
        public ItinerarySection {
            interestTags = nz(interestTags);
        }
    }

    public record ItineraryDay(
            Integer dayNumber,
            String date,
            String city,
            String theme,
            List<ItineraryItem> items,
            List<String> restaurantIds,
            List<DayMeal> meals) {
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
            List<Link> verifyLinks,
            PlaceVerification verification,
            // ---- 1.5 ----
            Boolean dayTrip,
            Integer distanceKm,
            // ---- 1.6 ----
            String itemKind,
            // ---- 1.8 ----
            Source eventSource) {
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
            List<Link> verifyLinks,
            PlaceVerification verification,
            RestaurantMenu menu,
            List<ReviewPoint> reviewPoints,
            List<Link> reviewLinks,
            // ---- 1.23 ----
            GooglePlaceFacts google) {
    }

    // ---------- google places (1.23) ----------

    public record ReviewExcerpt(String text, String author, Link authorLink, Integer rating, String when) {
    }

    public record GoogleReviewSummary(String text, String disclosure, Link reviewsLink, Link flagLink) {
    }

    public record GooglePlaceFacts(
            String placeId,
            BigDecimal rating,
            Integer reviewCount,
            String priceLevel,
            List<ReviewExcerpt> excerpts,
            GoogleReviewSummary reviewSummary,
            Link mapsLink) {
        public GooglePlaceFacts {
            excerpts = nz(excerpts);
        }
    }

    public record Attraction(String id, String name, GooglePlaceFacts google) {
    }

    public record CityPlaces(String city, List<Attraction> top, List<Attraction> gems) {
        public CityPlaces {
            top = nz(top);
            gems = nz(gems);
        }
    }

    public record PlacesToVisitSection(List<CityPlaces> cities, String attribution) {
        public PlacesToVisitSection {
            cities = nz(cities);
        }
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
            List<String> notEstimated,
            // ---- 1.5 ----
            String costTier,
            String tierReason,
            Integer shareOfBudgetPct,
            String fitExplanation,
            Money minimumEstimate,
            String minimumNote,
            LeanPlan leanPlan,
            // ---- 1.7 ----
            Boolean intercityAtRisk) {
    }

    /** 1.5. Deterministic low-cost variant of the whole trip. Every text field is server-built or validated. */
    public record LeanPlan(
            String status,
            Boolean fits,
            List<BudgetLine> lines,
            Money totalEstimated,
            Money totalInScope,
            Money difference,
            Integer shareOfBudgetPct,
            String flightOptionId,
            List<LeanTradeOff> tradeOffs,
            List<LeanDay> days,
            ShorterTrip shorterTrip,
            String trueMinimumStatement,
            String introText,
            Boolean introAiGenerated,
            List<String> notes) {
        public LeanPlan {
            lines = nz(lines);
            tradeOffs = nz(tradeOffs);
            days = nz(days);
            notes = nz(notes);
        }
    }

    public record LeanTradeOff(String code, String text, Money saving) {
    }

    public record LeanDay(
            Integer dayNumber, String date, String city, String kind, List<LeanItem> items, List<String> droppedItemIds) {
        public LeanDay {
            items = nz(items);
            droppedItemIds = nz(droppedItemIds);
        }
    }

    public record LeanItem(
            String sourceItemId,
            String title,
            String timeOfDay,
            String placeName,
            Money estimatedCost,
            Boolean dayTrip,
            Integer distanceKm,
            Boolean ruleBased,
            // ---- 1.6 ----
            Boolean costUnknown,
            // ---- 1.7 ----
            Boolean neutral,
            Boolean notPriced) {
    }

    public record ShorterTrip(
            Integer nightsCut, Integer newNights, String suggestedEndDate, Money totalInScope, Boolean fits, String note) {
    }

    public record UserBudget(BigDecimal amount, String currency, String scope, List<String> covers) {
    }

    public record BudgetLine(
            String category,
            String description,
            Money amount,
            String basis,
            Boolean inScope,
            String estimateKind,
            // ---- 1.5 ----
            String tier,
            String unitNote,
            // ---- 1.6 ----
            String lineKind) {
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
            List<Source> sources,
            // ---- 1.7 ----
            TransitPass transitPass) {
    }

    /** Server-built from a curated, sourced row (1.7). */
    public record TransitPass(
            String name, Money price, String period, String coverage, Source source, String lastChecked) {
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
