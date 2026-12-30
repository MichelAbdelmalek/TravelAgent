package com.travelagent.web.view;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.travelagent.web.AbstractWebTest;
import com.travelagent.web.client.AgentJson;
import com.travelagent.web.contract.PlanResult;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ConditionEvaluationResult;
import org.junit.jupiter.api.extension.ExecutionCondition;
import org.junit.jupiter.api.extension.ExtendWith;
import org.junit.jupiter.api.extension.ExtensionContext;
import org.springframework.mock.web.MockHttpSession;

/**
 * Writes standalone HTML snapshots of the UI to web/target/ui-snapshots/*.html for visual verification in a
 * browser pane (docs/process/PLAN_AMENDMENT_UI.md A4.9.4). Each file gets {@code <base href="http://localhost:8080/">} after
 * {@code <head>} so CSS, WebJars and JS load from a running dev server. Status variants also get a stub script
 * (snapshot file only, never a template) that replaces window.fetch with canned status.json bodies.
 *
 * <p>Skipped by the default run (it needs {@code -Dgroups=ui-snapshot} or {@code -Dui.snapshot=true}).
 * Regenerate from the project root (Docker running, same Maven container as {@code make test-java}):
 * <pre>
 * docker run --rm -v "$PWD":/repo -w /repo/web -v travelagent_m2:/root/.m2 \
 *   maven:3.9.11-eclipse-temurin-21 mvn -B test -Dgroups=ui-snapshot -Dtest=UiSnapshotTest
 * </pre>
 * Output: web/target/ui-snapshots/ (git-ignored). Open the files with file:// while the dev web app serves assets.
 */
@Tag("ui-snapshot")
@ExtendWith(UiSnapshotTest.OnlyWhenRequested.class)
class UiSnapshotTest extends AbstractWebTest {

    static class OnlyWhenRequested implements ExecutionCondition {
        @Override
        public ConditionEvaluationResult evaluateExecutionCondition(ExtensionContext context) {
            String groups = System.getProperty("groups", "");
            if (groups.contains("ui-snapshot") || "true".equals(System.getProperty("ui.snapshot"))) {
                return ConditionEvaluationResult.enabled("snapshot run requested");
            }
            return ConditionEvaluationResult.disabled("ui-snapshot runs only with -Dgroups=ui-snapshot or -Dui.snapshot=true");
        }
    }

    private static final String IP = "10.92.0.1";
    private static final Path OUT = Path.of("target", "ui-snapshots");
    private static final Pattern HEAD = Pattern.compile("<head[^>]*>", Pattern.CASE_INSENSITIVE);
    private static final String STATUS_JS_TAG = "<script src=\"/js/status.js\"></script>";

    private static void write(String name, String html) throws Exception {
        Files.createDirectories(OUT);
        Matcher m = HEAD.matcher(html);
        String out = m.find()
                ? html.substring(0, m.end()) + "<base href=\"http://localhost:8080/\">" + html.substring(m.end())
                : html;
        Files.writeString(OUT.resolve(name + ".html"), out, StandardCharsets.UTF_8);
        assertTrue(Files.size(OUT.resolve(name + ".html")) > 500, name + " looks empty");
    }

    private String page(String path) throws Exception {
        return mvc.perform(get(path).with(remoteAddr(IP))).andReturn().getResponse().getContentAsString();
    }

    private String plan(PlanResult plan, boolean print) throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of("t1", "Jane Traveler"));
        when(client.result(id)).thenReturn(Optional.of(plan));
        return mvc.perform(get("/plans/" + id + (print ? "/print" : "")).session(owner).with(remoteAddr(IP)))
                .andReturn().getResponse().getContentAsString();
    }

    private static PlanResult withBudget(String status, boolean notEstimated) throws Exception {
        try (InputStream in = UiSnapshotTest.class.getResourceAsStream("/fixtures/plan-result-v12.json")) {
            JsonNode root = AgentJson.lenient().readTree(in);
            ObjectNode b = (ObjectNode) root.get("budget");
            b.put("status", status);
            if (!notEstimated) {
                b.putArray("not_estimated");
            }
            return AgentJson.lenient().treeToValue(root, PlanResult.class);
        }
    }

    @Test
    void verifiedPlaceEvidenceLinkHasNoWarningBadge() throws Exception {
        String full = plan(fixture("plan-result-v14.json"), false);
        int a = full.indexOf("id=\"tab-itinerary\"");
        int b = full.indexOf("id=\"tab-budget\"");
        assertTrue(a > 0 && b > a);
        String html = full.substring(a, b); // the itinerary and food tabs
        int from = 0;
        int seen = 0;
        while ((from = html.indexOf("place-verified", from)) >= 0) {
            int end = html.indexOf("</li>", from);
            assertFalse(html.substring(from, end).contains("text-bg-warning"), "OSM evidence must not look like a warning");
            from = end;
            seen++;
        }
        assertTrue(seen >= 1);
        if (full.contains("passportindex.org")) { // the checker keeps its non-official badge
            assertTrue(full.contains("Not an official site"));
        }
    }

    @Test
    void staticPages() throws Exception {
        write("landing", page("/"));
        write("wizard", page("/plan/new"));
        write("privacy", page("/privacy"));
        write("disclaimer", page("/disclaimer"));
        write("error", page("/plans/" + UUID.randomUUID()));
    }

    @Test
    void planFixturesAndPrint() throws Exception {
        Map<String, String> fixtures = Map.of(
                "rich", "plan-result.json",
                "flights", "plan-result-flights.json",
                "v12", "plan-result-v12.json",
                "malicious", "plan-result-malicious.json",
                "v12-malicious", "plan-result-v12-malicious.json",
                "flights-malicious", "plan-result-flights-malicious.json");
        for (Map.Entry<String, String> e : fixtures.entrySet()) {
            PlanResult p = fixture(e.getValue());
            write("plan-" + e.getKey(), plan(p, false));
            write("print-" + e.getKey(), plan(p, true));
        }
        write("plan-budget-incomplete", plan(withBudget("INCOMPLETE", true), false));
        write("plan-budget-under", plan(withBudget("UNDER", false), false));
        write("plan-budget-over", plan(withBudget("OVER", false), false));
    }

    @Test
    void statusPageAndStubbedVariants() throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of("t1", "Jane Traveler"));
        String html = mvc.perform(get("/plans/" + id + "/status").session(owner).with(remoteAddr(IP)))
                .andReturn().getResponse().getContentAsString();
        write("status", html);
        assertTrue(html.contains(STATUS_JS_TAG), "status.js tag not found; stub injection needs updating");

        String agentsEarly = agents("SUCCEEDED", "RUNNING", "RUNNING", "PENDING", "PENDING", "PENDING", "PENDING", "PENDING", "PENDING");
        String agentsAi = agents("SUCCEEDED", "SUCCEEDED", "FALLBACK", "SUCCEEDED", "FAILED", "SKIPPED", "SUCCEEDED", "SUCCEEDED", "RUNNING");
        write("status-running-45", withStub(html, 200, body("RUNNING", 45, agentsEarly, false, false)));
        write("status-ai-writing-80", withStub(html, 200, body("RUNNING", 80, agentsAi, false, false)));
        write("status-failed", withStub(html, 200, body("FAILED", 60, agentsAi, true, true)));
        write("status-expired", withStub(html, 404, "{}"));
    }

    private static final String[] NAMES = {"PLANNER", "VISA", "FLIGHTS", "HOTELS", "ITINERARY", "DINING", "ESSENTIALS", "BUDGET", "SYNTHESIZER"};

    private static String agents(String... states) {
        StringBuilder sb = new StringBuilder("[");
        for (int i = 0; i < states.length; i++) {
            if (i > 0) {
                sb.append(',');
            }
            sb.append("{\"name\":\"").append(NAMES[i]).append("\",\"label\":\"").append(NAMES[i].charAt(0))
                    .append(NAMES[i].substring(1).toLowerCase()).append("\",\"status\":\"").append(states[i])
                    .append("\",\"message\":\"").append(states[i].equals("RUNNING") ? "Working on it" : "Done").append("\"}");
        }
        return sb.append(']').toString();
    }

    private static String body(String status, int pct, String agents, boolean done, boolean failed) {
        return "{\"status\":\"" + status + "\",\"progress_pct\":" + pct + ",\"agents\":" + agents
                + ",\"done\":" + done + ",\"failed\":" + failed + ",\"redirect\":\"/plans/x\"}";
    }

    /** Stub placed before status.js in the snapshot file only. */
    private static String withStub(String html, int httpStatus, String json) {
        String stub = "<script>window.fetch=function(){return Promise.resolve(new Response(" + quote(json)
                + ",{status:" + httpStatus + ",headers:{'Content-Type':'application/json'}}));};</script>";
        return html.replace(STATUS_JS_TAG, stub + STATUS_JS_TAG);
    }

    private static String quote(String s) {
        return "'" + s.replace("\\", "\\\\").replace("'", "\\'") + "'";
    }
}
