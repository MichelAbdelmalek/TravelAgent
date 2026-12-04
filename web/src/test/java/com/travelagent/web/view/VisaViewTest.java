package com.travelagent.web.view;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.travelagent.web.client.AgentJson;
import com.travelagent.web.config.AppProperties;
import com.travelagent.web.contract.PlanResult;
import com.travelagent.web.security.LinkPolicy;
import java.io.InputStream;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

/** VisaView mapping of contract 1.4 provenance to labels, the friendly unknown wording and the provenance note. */
class VisaViewTest {

    private final LinkHelper links = new LinkHelper(new LinkPolicy(new AppProperties.Links(List.of(), List.of(), List.of())));
    private final Fmt fmt = new Fmt();

    private JsonNode tree() throws Exception {
        try (InputStream in = VisaViewTest.class.getResourceAsStream("/fixtures/plan-result-v14.json")) {
            return AgentJson.lenient().readTree(in);
        }
    }

    private VisaView view(JsonNode root) throws Exception {
        return VisaView.of(AgentJson.lenient().treeToValue(root, PlanResult.class), Map.of("t1", "Jane", "t2", "Sam"),
                "job", links, fmt);
    }

    private VisaView.FactView factOf(String name) throws Exception {
        VisaView v = view(tree());
        return v.checklists().get(0).groups().stream().flatMap(g -> g.items().stream())
                .filter(i -> i.name().startsWith(name)).findFirst().orElseThrow().fact();
    }

    @Test
    void unverifiedIsOnlyTrueForSearchAiAndResearchedSecondary() throws Exception {
        assertFalse(factOf("Fetched item").unverified());
        assertFalse(factOf("Travel medical insurance").unverified());
        assertFalse(factOf("Researched official item").unverified());
        assertFalse(factOf("Draft curated item").unverified());
        assertTrue(factOf("Researched secondary item").unverified());
        assertTrue(factOf("Search item").unverified());
    }

    @Test
    void labelsPerOrigin() throws Exception {
        assertEquals("", factOf("Fetched item").originLabel());
        assertEquals("Checked today", factOf("Fetched item").dateText());
        assertEquals("", factOf("Travel medical insurance").originLabel());
        assertEquals("Found on official page 2 Dec 2026", factOf("Researched official item").originLabel());
        assertEquals("Researched (unverified)", factOf("Researched secondary item").originLabel());
        assertEquals("Not an official site", factOf("Researched secondary item").note());
        assertEquals("Found by web search on 2 Dec 2026", factOf("Search item").originLabel());
        assertTrue(factOf("Draft curated item").draft());
        assertEquals("", factOf("Draft curated item").originLabel());
        assertTrue(factOf("Bank statements").draft());
        assertEquals("Found on official page 2 Dec 2026", factOf("Bank statements").originLabel());
    }

    @Test
    void researchedNeverLooksOfficialEvenWithAnUnknownSourceKind() throws Exception {
        JsonNode root = tree();
        ObjectNode fact = (ObjectNode) root.get("visa").get("documents").get(0).get("fact");
        fact.put("source_kind", "<script>");
        VisaView.FactView f = view(root).checklists().get(0).groups().stream().flatMap(g -> g.items().stream())
                .filter(i -> i.name().startsWith("Bank")).findFirst().orElseThrow().fact();
        assertEquals("Researched (unverified)", f.originLabel());
        assertTrue(f.unverified());
    }

    @Test
    void nullFactIsQuietNotAClaim() {
        VisaView v = VisaView.of(null, null, null, links, fmt);
        assertEquals(VisaView.EMPTY, v);
    }

    @Test
    void unknownEntryRowHasFriendlyLeadEmbassyAndPortal() throws Exception {
        VisaView v = view(tree());
        VisaView.EntryRow e = v.entry().stream().filter(x -> "t2".equals(x.ref())).findFirst().orElseThrow();
        assertTrue(e.notDetermined());
        assertEquals("We could not confirm the entry rule for Egypt (EG) passport holders visiting France (FR).",
                e.unknownLead());
        assertEquals("the France (FR) embassy in United Arab Emirates (AE) (if you live elsewhere, ask in your country of residence)",
                e.unknownEmbassy());
        assertNotNull(e.portal());
        assertEquals("Not confirmed", e.label());
        assertEquals("", e.limit());
    }

    @Test
    void embassyHintOnlyWhenNoNationalityIsTheResidenceCountry() throws Exception {
        // a US national who lives in Egypt: the entry rule is unknown, none of the nationalities is EG
        JsonNode root = tree();
        ((ObjectNode) root.get("visa")).put("residence_country", "EG");
        ObjectNode t2 = (ObjectNode) root.get("visa").get("per_traveler").get(1);
        ((ObjectNode) t2.get("by_nationality").get(0)).put("nationality", "US");
        VisaView.EntryRow us = view(root).entry().stream().filter(x -> "t2".equals(x.ref())).findFirst().orElseThrow();
        assertTrue(us.unknownEmbassy().contains("if you live elsewhere"), us.unknownEmbassy());
        // an Egyptian national who lives in Egypt: no hint
        ((ObjectNode) t2.get("by_nationality").get(0)).put("nationality", "EG");
        VisaView.EntryRow eg = view(root).entry().stream().filter(x -> "t2".equals(x.ref())).findFirst().orElseThrow();
        assertFalse(eg.unknownEmbassy().contains("if you live elsewhere"), eg.unknownEmbassy());
        assertEquals("the France (FR) embassy in Egypt (EG)", eg.unknownEmbassy());
    }

    @Test
    void channelUnknownFlagAndLead() throws Exception {
        JsonNode root = tree();
        assertFalse(view(root).channelUnknown());
        ((ObjectNode) root.get("visa").get("application")).put("channel", "UNKNOWN");
        VisaView v = view(root);
        assertTrue(v.channelUnknown());
        assertEquals("We could not confirm which centre handles France (FR) visas in United Arab Emirates (AE).",
                v.channelUnknownLead());
        assertNotNull(v.portal());
    }

    private String note(int today, int curated, int ro, int rs, int draft) throws Exception {
        JsonNode root = tree();
        ObjectNode ps = (ObjectNode) root.get("visa").get("provenance_summary");
        ps.put("official_today", today).put("curated", curated).put("researched_official", ro)
                .put("researched_secondary", rs).put("draft", draft);
        VisaView.ProvenanceNote n = view(root).provenance();
        return n == null ? null : n.text();
    }

    @Test
    void provenanceNoteSingularPluralAndZeroOmission() throws Exception {
        assertEquals("14 items confirmed on official pages today \u00b7 6 from our reviewed list \u00b7 3 found on "
                + "official pages automatically \u00b7 2 drafts awaiting review. Badges mark only the last two kinds.",
                note(14, 6, 3, 0, 2));
        assertEquals("1 item confirmed on official pages today \u00b7 1 draft awaiting review. "
                + "Badges mark only the last two kinds.", note(1, 0, 0, 0, 1));
        assertEquals("5 items confirmed on official pages today.", note(5, 0, 0, 0, 0));
        assertEquals("2 from our reviewed list.", note(0, 2, 0, 0, 0));
        assertNull(note(0, 0, 0, 0, 0));
        assertTrue(note(0, 0, 0, 2, 0).contains("researched from non-official sources (unverified)"));
    }

    @Test
    void provenanceNoteIsNullWhenSummaryIsMissingAndIgnoresNegatives() throws Exception {
        JsonNode root = tree();
        ((ObjectNode) root.get("visa")).putNull("provenance_summary");
        assertNull(view(root).provenance());
        assertNull(note(-4, 0, 0, 0, 0));
    }

    @Test
    void draftFactShowsDraftBadge() throws Exception {
        JsonNode root = tree();
        ObjectNode fact = (ObjectNode) root.get("visa").get("per_traveler").get(0).get("fact");
        fact.put("draft", true);
        VisaView.EntryRow row = view(root).entry().get(0);
        assertEquals("Draft, verify at the official source", row.originText());
        assertTrue(row.originCss().contains("text-bg-warning"));
        ((ObjectNode) root.get("visa").get("per_traveler").get(0).get("fact")).put("draft", false).put("confidence", "LOW");
        assertEquals("Curated (low confidence), verify", view(root).entry().get(0).originText());
    }

    @Test
    void entryReadLiveFromResearch() throws Exception {
        JsonNode root;
        try (InputStream in = VisaViewTest.class.getResourceAsStream("/fixtures/plan-result-v18.json")) {
            root = AgentJson.lenient().readTree(in);
        }
        ObjectNode row = (ObjectNode) root.get("visa").get("entry_research").get(0);
        row.put("outcome", "FOUND_OFFICIAL").putNull("reason");
        assertTrue(view(root).entryReadLive());
        row.put("reason", "CACHED");
        assertFalse(view(root).entryReadLive());
        row.put("outcome", "NOT_FOUND").putNull("reason");
        assertFalse(view(root).entryReadLive());
    }
}
