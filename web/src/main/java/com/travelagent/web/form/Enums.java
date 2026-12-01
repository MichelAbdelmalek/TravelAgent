package com.travelagent.web.form;

/**
 * Wire enums shared by forms and mapping. Constant names are exactly the UPPER_SNAKE values of the contract.
 */
public final class Enums {

    private Enums() {
    }

    public enum TripPurpose { TOURISM, BUSINESS, FAMILY_VISIT, FRIENDS_VISIT, TRANSIT, MEDICAL, OTHER }

    public enum ResidenceStatus {
        CITIZEN, PERMANENT_RESIDENT, RESIDENCE_PERMIT, STUDENT_PERMIT, WORK_PERMIT, OTHER
    }

    public enum DatesMode { EXACT, FLEXIBLE }

    public enum AgeGroup {
        INFANT, CHILD, TEEN, ADULT, SENIOR;

        /** 0-1 infant, 2-11 child, 12-17 teen, 18-64 adult, 65+ senior. */
        public static AgeGroup forAge(int age) {
            if (age <= 1) {
                return INFANT;
            }
            if (age <= 11) {
                return CHILD;
            }
            if (age <= 17) {
                return TEEN;
            }
            if (age <= 64) {
                return ADULT;
            }
            return SENIOR;
        }
    }

    public enum BudgetScope { TOTAL, PER_PERSON }

    public enum BudgetItem {
        FLIGHTS, ACCOMMODATION, FOOD, ACTIVITIES, LOCAL_TRANSPORT, VISA_FEES, INSURANCE, CONNECTIVITY, SHOPPING_MISC
    }

    public enum DietTag {
        VEGAN, VEGETARIAN, PESCATARIAN, HALAL, KOSHER, GLUTEN_FREE, LACTOSE_FREE, NUT_FREE, LOW_SODIUM, DIABETIC, OTHER
    }

    public enum Pace { RELAXED, BALANCED, PACKED }

    public enum TravelStyle {
        CULTURE, NATURE, ADVENTURE, FOOD, NIGHTLIFE, SHOPPING, FAMILY, ROMANTIC, LUXURY, BUDGET, WELLNESS, BUSINESS
    }

    public enum AccommodationType { HOTEL, APARTMENT, RESORT, HOSTEL, GUESTHOUSE, BNB, VILLA }

    public enum MustHave {
        WIFI, BREAKFAST, POOL, PARKING, KITCHEN, FAMILY_ROOM, ACCESSIBLE_ROOM, AIR_CONDITIONING, GYM, PET_FRIENDLY
    }

    public enum CabinClass { ECONOMY, PREMIUM_ECONOMY, BUSINESS, FIRST }
}
