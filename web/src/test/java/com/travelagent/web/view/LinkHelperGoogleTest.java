package com.travelagent.web.view;

import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;

import com.travelagent.web.config.AppProperties;
import com.travelagent.web.contract.Link;
import com.travelagent.web.contract.PlanResult;
import com.travelagent.web.security.LinkPolicy;
import java.math.BigDecimal;
import java.util.List;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;

/** The web accepts a Google maps link only over https and only on google.com, independently of the agent. */
class LinkHelperGoogleTest {

    private final LinkHelper links = new LinkHelper(new LinkPolicy(new AppProperties.Links(List.of(), List.of(), List.of())));

    private GooglePlaceView view(String url) {
        Link l = new Link(url, "Google Maps", "MAP", null, "COMMERCIAL", true, false, null);
        PlanResult.GooglePlaceFacts g = new PlanResult.GooglePlaceFacts("p1", new BigDecimal("4.4"), 10, null, List.of(), null, l);
        return links.google(g);
    }

    @ParameterizedTest
    @CsvSource({
            "https://www.google.com/maps/search/?api=1&query=Paris, true",
            "http://www.google.com/maps/search/?api=1&query=Paris, false",
            "https://evil-google.com/maps, false",
            "https://google.com.evil.example/maps, false",
            "http://google.com@evil.example/maps, false",
            "https://google.com@evil.example/maps, false"})
    void mapsLinkNeedsHttpsAndGoogleHost(String url, boolean kept) {
        if (kept) {
            assertNotNull(view(url).maps());
        } else {
            assertNull(view(url).maps());
        }
    }
}
