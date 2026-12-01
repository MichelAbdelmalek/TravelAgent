package com.travelagent.web.security;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.travelagent.web.config.AppProperties;
import com.travelagent.web.contract.Link;
import com.travelagent.web.security.LinkPolicy.Trust;
import com.travelagent.web.view.LinkView;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

class LinkPolicyTest {

    private final LinkPolicy policy = new LinkPolicy(new AppProperties.Links(List.of(), List.of(), List.of()));

    private static Link link(String url, String kind) {
        return new Link(url, "label", kind, null, "GOVERNMENT", true, true);
    }

    @Test
    void classifiesOfficialDomains() {
        assertEquals(Trust.GOVERNMENT, policy.classify("www.gov.uk"));
        assertEquals(Trust.GOVERNMENT, policy.classify("france-visas.gouv.fr"));
        assertEquals(Trust.GOVERNMENT, policy.classify("travel.state.gov"));
        assertEquals(Trust.GOVERNMENT, policy.classify("exteriores.gob.es"));
        assertEquals(Trust.GOVERNMENT, policy.classify("www.sem.admin.ch"));
        assertEquals(Trust.GOVERNMENT, policy.classify("home-affairs.ec.europa.eu"));
        assertEquals(Trust.AUTHORIZED_PROVIDER, policy.classify("visa.vfsglobal.com"));
        assertEquals(Trust.AUTHORIZED_PROVIDER, policy.classify("tlscontact.com"));
        assertEquals(Trust.COMMERCIAL, policy.classify("www.booking.com"));
    }

    @Test
    void passportIndexIsCommercialNeverOfficial() {
        assertEquals(Trust.COMMERCIAL, policy.classify("passportindex.org"));
        assertEquals(Trust.COMMERCIAL, policy.classify("www.passportindex.org"));
        assertEquals(Trust.UNKNOWN, policy.classify("passportindex.org.evil.io"));
    }

    @Test
    void lookalikesAreNotOfficial() {
        assertEquals(Trust.UNKNOWN, policy.classify("vfsglobal.com.evil.io"));
        assertEquals(Trust.UNKNOWN, policy.classify("gov-uk.com"));
        assertEquals(Trust.UNKNOWN, policy.classify("mygov.com"));
        assertEquals(Trust.UNKNOWN, policy.classify("evilvfsglobal.com"));
        assertEquals(Trust.UNKNOWN, policy.classify("xn--gov-uk-9ya.gov.uk"));
        assertEquals(Trust.UNKNOWN, policy.classify("go.to"));
        assertEquals(Trust.UNKNOWN, policy.classify(""));
        assertEquals(Trust.UNKNOWN, policy.classify(null));
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "javascript:alert(1)",
            "data:text/html,<script>alert(1)</script>",
            "vbscript:msgbox(1)",
            "file:///etc/passwd",
            "ftp://example.com/file",
            "//example.com/path",
            "/relative/path",
            "https://user:pass@example.com/",
            "http://127.0.0.1/admin",
            "http://169.254.169.254/latest/meta-data",
            "http://[::1]/",
            "http://localhost/",
            "https://exa mple.com/",
            "https://example.com/\"onmouseover=\"alert(1)",
            "",
            "   "})
    void unsafeUrlsAreRejected(String url) {
        assertTrue(policy.toView(link(url, "INFO"), false).isEmpty(), url);
    }

    @Test
    void overlongUrlIsRejected() {
        String url = "https://example.com/" + "a".repeat(2100);
        assertTrue(policy.toView(link(url, "INFO"), false).isEmpty());
    }

    @Test
    void nullAndMissingUrlAreRejected() {
        assertTrue(policy.toView(null, false).isEmpty());
        assertTrue(policy.toView(new Link(null, "x", null, null, null, null, null), false).isEmpty());
    }

    @Test
    void trustIsRecomputedAndServerClaimIsIgnored() {
        Link claimsGov = new Link("https://vfsglobal.com.evil.io/apply", "Book", "APPOINTMENT",
                "vfsglobal.com", "AUTHORIZED_PROVIDER", true, true);
        LinkView v = policy.toView(claimsGov, true).orElseThrow();
        assertFalse(v.official());
        assertEquals("UNKNOWN", v.trust());
        assertEquals("UNOFFICIAL", v.warning());
    }

    @Test
    void officialVisaLinkHasNoWarning() {
        LinkView v = policy.toView(link("https://france-visas.gouv.fr/", "OFFICIAL"), true).orElseThrow();
        assertTrue(v.official());
        assertNull(v.warning());
        assertEquals("france-visas.gouv.fr", v.domain());
    }

    @Test
    void mapLinksInVisaSectionAreNotFlagged() {
        LinkView v = policy.toView(link("https://www.google.com/maps/search/?api=1&query=x", "MAP"), true).orElseThrow();
        assertNull(v.warning());
    }

    @Test
    void nonVisaLinksAreNotFlaggedUnofficial() {
        LinkView v = policy.toView(link("https://www.booking.com/searchresults.html?ss=Paris", "BOOKING"), false).orElseThrow();
        assertNull(v.warning());
    }

    @Test
    void linksNotSeenInAToolResultAreMarkedUnverified() {
        Link l = new Link("https://example.org/page", "Page", "INFO", null, "UNKNOWN", false, false);
        LinkView v = policy.toView(l, false).orElseThrow();
        assertEquals("UNVERIFIED", v.warning());
        assertTrue(v.unverified());
    }

    @Test
    void deadLinksShowTheUnverifiedBadge() {
        Link l = new Link("https://example.org/page", "Page", "INFO", null, "UNKNOWN", true, false);
        assertTrue(policy.toView(l, false).orElseThrow().unverified());
        Link ok = new Link("https://example.org/page", "Page", "INFO", null, "UNKNOWN", true, true);
        assertFalse(policy.toView(ok, false).orElseThrow().unverified());
    }

    @Test
    void labelFallsBackToTheDomainAndIsCapped() {
        Link l = new Link("https://example.org/page", "  ", "INFO", null, null, true, true);
        assertEquals("example.org", policy.toView(l, false).orElseThrow().label());
        Link longLabel = new Link("https://example.org/page", "x".repeat(500), "INFO", null, null, true, true);
        assertEquals(120, policy.toView(longLabel, false).orElseThrow().label().length());
    }

    @Test
    void validationNormalizesAndKeepsHttpAndHttps() {
        assertNotNull(policy.validate("http://example.org/a").orElse(null));
        assertNotNull(policy.validate("HTTPS://Example.org/a?b=c").orElse(null));
    }
}
