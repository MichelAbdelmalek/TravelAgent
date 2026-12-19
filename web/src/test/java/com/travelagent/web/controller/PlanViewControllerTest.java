package com.travelagent.web.controller;

import static org.hamcrest.Matchers.containsString;
import static org.hamcrest.Matchers.not;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.redirectedUrl;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.view;

import com.travelagent.web.AbstractWebTest;
import com.travelagent.web.client.AgentServiceException;
import com.travelagent.web.contract.PlanResult;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpSession;

class PlanViewControllerTest extends AbstractWebTest {

    private static final Pattern EXTERNAL_ANCHOR = Pattern.compile("<a\\s[^>]*href=\"https?://[^\"]*\"[^>]*>");

    private String render(String fixture, String ip) throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of("t1", "Jane Traveler"));
        when(client.result(id)).thenReturn(Optional.of(fixture(fixture)));
        return mvc.perform(get("/plans/" + id).session(owner).with(remoteAddr(ip)))
                .andExpect(status().isOk())
                .andExpect(view().name("plan"))
                .andReturn().getResponse().getContentAsString();
    }

    private static void assertAllExternalAnchorsAreHardened(String html) {
        Matcher m = EXTERNAL_ANCHOR.matcher(html);
        int count = 0;
        while (m.find()) {
            String tag = m.group();
            for (String token : new String[] {"noopener", "noreferrer", "nofollow"}) {
                assertTrue(tag.matches("(?s).*rel=\"[^\"]*\\b" + token + "\\b[^\"]*\".*"), token + " missing in " + tag);
            }
            assertTrue(tag.contains("target=\"_blank\""), tag);
            count++;
        }
        assertTrue(count > 0, "expected at least one external link");
    }

    @Test
    void rendersAllEightTabsAndTheNames() throws Exception {
        String html = render("plan-result.json", "10.50.0.1");
        for (String tab : new String[] {"overview", "visa", "flights", "hotels", "itinerary", "food", "budget", "checklist"}) {
            assertTrue(html.contains("id=\"tab-" + tab + "\""), "missing tab " + tab);
        }
        assertTrue(html.contains("10 days in Paris and Nice"));
        assertTrue(html.contains("Jane Traveler"), "traveler name from the registry should be shown");
        assertTrue(html.contains("Not legal or immigration advice"), "visa disclaimer banner");
        assertTrue(html.contains("<strong>relaxed</strong>"), "markdown summary rendered");
        assertTrue(html.contains("Simplified version"), "FALLBACK flights banner");
        assertTrue(html.contains("Chez Layla"));
        assertTrue(html.contains("Book visa appointment"));
        assertAllExternalAnchorsAreHardened(html);
    }

    @Test
    void maliciousContentIsEscapedOrRemoved() throws Exception {
        String html = render("plan-result-malicious.json", "10.50.0.2");

        assertThat(html, not(containsString("<script>alert")));
        assertThat(html, not(containsString("javascript:")));
        assertThat(html, not(containsString("data:text/html")));
        assertThat(html, not(containsString("<img src=x")));
        assertThat(html, not(containsString("<iframe")));
        assertThat(html, not(containsString("user:pass")));
        assertThat(html, not(containsString("alert(5)")));
        assertTrue(html.contains("&lt;script&gt;"), "text must be escaped, not dropped silently");
        assertAllExternalAnchorsAreHardened(html);

        // Look-alike provider domain: shown, but flagged as not official.
        int idx = html.indexOf("https://vfsglobal.com.evil.io/apply");
        assertTrue(idx > 0, "look-alike link should still be listed (so users can see it)");
        String tail = html.substring(idx, Math.min(html.length(), idx + 1800));
        assertTrue(tail.contains("Not an official site"), tail);

        // A link that was not seen in a tool result is flagged as unofficial; "Unverified" is only for failed checks.
        int idx2 = html.indexOf("https://fast-track-visas.example.com/pay");
        assertTrue(idx2 > 0);
        String tail2 = html.substring(idx2, Math.min(html.length(), idx2 + 1800));
        assertTrue(tail2.contains("Not an official site") && !tail2.contains("Unverified"), tail2);

        // A genuine government source is badged official.
        int idx3 = html.indexOf("https://www.gov.uk/foreign-travel-advice");
        assertTrue(idx3 > 0);
        assertTrue(html.substring(idx3, Math.min(html.length(), idx3 + 1800)).contains("Official"));
    }

    private static void assertThat(String actual, org.hamcrest.Matcher<String> matcher) {
        org.hamcrest.MatcherAssert.assertThat(actual, matcher);
    }

    @Test
    void unfinishedJobRedirectsToStatusPage() throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of());
        when(client.result(id)).thenReturn(Optional.empty());
        mvc.perform(get("/plans/" + id).session(owner).with(remoteAddr("10.50.0.3")))
                .andExpect(status().is3xxRedirection())
                .andExpect(redirectedUrl("/plans/" + id + "/status"));
    }

    @Test
    void foreignOrUnknownPlansGet404() throws Exception {
        UUID id = UUID.randomUUID();
        ownerSession(id, Map.of());
        when(client.result(id)).thenReturn(Optional.of(fixture("plan-result.json")));
        mvc.perform(get("/plans/" + id).session(strangerSession()).with(remoteAddr("10.50.0.4")))
                .andExpect(status().isNotFound());
        mvc.perform(get("/plans/" + id + "/print").session(strangerSession()).with(remoteAddr("10.50.0.4")))
                .andExpect(status().isNotFound());
        mvc.perform(get("/plans/" + UUID.randomUUID()).session(strangerSession()).with(remoteAddr("10.50.0.4")))
                .andExpect(status().isNotFound());
        mvc.perform(get("/plans/zzz").with(remoteAddr("10.50.0.4"))).andExpect(status().isNotFound());
    }

    @Test
    void expiredPlanShowsTheGenericNotFoundPage() throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of());
        when(client.result(id)).thenThrow(new AgentServiceException.NotFound());
        mvc.perform(get("/plans/" + id).session(owner).with(remoteAddr("10.50.0.5")))
                .andExpect(status().isNotFound())
                .andExpect(content().string(containsString("may have expired")));
    }

    @Test
    void printViewExpandsEverySection() throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of("t1", "Jane Traveler"));
        when(client.result(id)).thenReturn(Optional.of(fixture("plan-result.json")));
        String html = mvc.perform(get("/plans/" + id + "/print").session(owner).with(remoteAddr("10.50.0.6")))
                .andExpect(status().isOk())
                .andExpect(view().name("plan-print"))
                .andReturn().getResponse().getContentAsString();
        for (String heading : new String[] {"Overview", "Visa and entry requirements", "Flights", "Hotels",
                "Itinerary", "Food", "Budget", "Checklist"}) {
            assertTrue(html.contains("<h2>" + heading + "</h2>"), heading);
        }
        assertAllExternalAnchorsAreHardened(html);
    }

    @Test
    void deleteRemovesTheJobEverywhere() throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of());
        mvc.perform(post("/plans/" + id + "/delete").session(owner).with(csrf()).with(remoteAddr("10.50.0.7")))
                .andExpect(status().is3xxRedirection())
                .andExpect(redirectedUrl("/"));
        verify(client).delete(id);
        assertTrue(registry.findFor(owner, id).isEmpty());
    }

    @Test
    void deleteRequiresOwnershipAndCsrf() throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of());
        mvc.perform(post("/plans/" + id + "/delete").session(owner).with(remoteAddr("10.50.0.8")))
                .andExpect(status().isForbidden());
        mvc.perform(post("/plans/" + id + "/delete").session(strangerSession()).with(csrf()).with(remoteAddr("10.50.0.8")))
                .andExpect(status().isNotFound());
        assertTrue(registry.findFor(owner, id).isPresent());
    }

    private String renderBasedOn(String basedOn, String ip) throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of("t1", "Jane Traveler"));
        com.fasterxml.jackson.databind.JsonNode root = com.travelagent.web.client.AgentJson.lenient()
                .valueToTree(fixture("plan-result.json"));
        if (basedOn != null) {
            ((com.fasterxml.jackson.databind.node.ObjectNode) root).put("based_on_job_id", basedOn);
        }
        when(client.result(id)).thenReturn(Optional.of(
                com.travelagent.web.client.AgentJson.lenient().treeToValue(root, PlanResult.class)));
        return mvc.perform(get("/plans/" + id).session(owner).with(remoteAddr(ip)))
                .andExpect(status().isOk()).andReturn().getResponse().getContentAsString();
    }

    @Test
    void based_on_line_links_to_parent() throws Exception {
        UUID parent = UUID.randomUUID();
        String html = renderBasedOn(parent.toString(), "10.50.0.20");
        assertTrue(html.contains("plan-based-on") && html.contains("Based on an earlier plan"));
        assertTrue(html.contains("href=\"/plans/" + parent + "\""), html);
    }

    @Test
    void based_on_line_absent_when_malformed_or_missing() throws Exception {
        assertFalse(renderBasedOn("javascript:x", "10.50.0.21").contains("plan-based-on"));
        assertFalse(renderBasedOn(null, "10.50.0.22").contains("plan-based-on"));
    }
}
