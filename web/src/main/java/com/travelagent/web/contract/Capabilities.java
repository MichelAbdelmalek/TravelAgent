package com.travelagent.web.contract;

import java.util.Map;

public record Capabilities(
        boolean amadeusEnabled,
        boolean placesEnabled,
        boolean webFetchEnabled,
        Map<String, String> models,
        String contractVersion) {

    public static Capabilities unknown() {
        return new Capabilities(false, false, false, Map.of(), null);
    }

    public boolean livePrices() {
        return amadeusEnabled;
    }
}
