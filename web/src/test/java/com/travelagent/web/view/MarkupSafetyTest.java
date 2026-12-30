package com.travelagent.web.view;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;

import com.travelagent.web.AbstractWebTest;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.stream.Collectors;
import java.util.stream.Stream;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.MethodSource;
import org.springframework.mock.web.MockHttpSession;

/**
 * CSP and art safety (docs/process/PLAN_AMENDMENT_UI.md A4.9.2): every rendered page and every template/static file must keep
 * the strict CSP intact (no inline script or style, no handlers, no embeds, same-origin assets, accessible SVG).
 * The login page is covered by {@link MarkupSafetyLoginTest} because it needs the auth profile switched on.
 */
class MarkupSafetyTest extends AbstractWebTest {

    private static final String IP = "10.91.0.1";

    private static final Pattern INLINE_SCRIPT = Pattern.compile("<script(?![^>]*\\bsrc\\s*=)[^>]*>", Pattern.CASE_INSENSITIVE);
    private static final Pattern STYLE_ATTR = Pattern.compile("\\sstyle\\s*=", Pattern.CASE_INSENSITIVE);
    private static final Pattern HANDLER = Pattern.compile("\\son[a-z]+\\s*=\\s*[\"']", Pattern.CASE_INSENSITIVE);
    private static final Pattern EMBEDS = Pattern.compile("<(iframe|object|embed|foreignObject)\\b", Pattern.CASE_INSENSITIVE);
    private static final Pattern SCRIPT_TAG = Pattern.compile("<script\\b[^>]*>", Pattern.CASE_INSENSITIVE);
    private static final Pattern LINK_TAG = Pattern.compile("<link\\b[^>]*>", Pattern.CASE_INSENSITIVE);
    private static final Pattern IMG_TAG = Pattern.compile("<img\\b[^>]*>", Pattern.CASE_INSENSITIVE);
    private static final Pattern SVG_TAG = Pattern.compile("<svg\\b[^>]*>", Pattern.CASE_INSENSITIVE);

    /** How a page is reached. */
    enum Kind { GET, PLAN, PRINT, STATUS, ERROR }

    record Page(String label, Kind kind, String arg) {
        @Override
        public String toString() {
            return label;
        }
    }

    static final List<String> FIXTURES = List.of("plan-result.json", "plan-result-v12.json", "plan-result-flights.json",
            "plan-result-malicious.json", "plan-result-v12-malicious.json", "plan-result-flights-malicious.json", "plan-result-v14.json", "plan-result-v14-malicious.json");

    static Stream<Page> pages() {
        List<Page> pages = new ArrayList<>();
        pages.add(new Page("landing", Kind.GET, "/"));
        pages.add(new Page("wizard", Kind.GET, "/plan/new"));
        pages.add(new Page("privacy", Kind.GET, "/privacy"));
        pages.add(new Page("disclaimer", Kind.GET, "/disclaimer"));
        pages.add(new Page("error", Kind.ERROR, null));
        pages.add(new Page("status", Kind.STATUS, null));
        for (String f : FIXTURES) {
            pages.add(new Page("plan " + f, Kind.PLAN, f));
            pages.add(new Page("print " + f, Kind.PRINT, f));
        }
        return pages.stream();
    }

    private String render(Page p) throws Exception {
        switch (p.kind()) {
            case GET:
                return mvc.perform(get(p.arg()).with(remoteAddr(IP))).andReturn().getResponse().getContentAsString();
            case ERROR:
                return mvc.perform(get("/plans/" + UUID.randomUUID()).with(remoteAddr(IP)))
                        .andReturn().getResponse().getContentAsString();
            case STATUS: {
                UUID id = UUID.randomUUID();
                MockHttpSession owner = ownerSession(id, Map.of("t1", "Jane Traveler"));
                return mvc.perform(get("/plans/" + id + "/status").session(owner).with(remoteAddr(IP)))
                        .andReturn().getResponse().getContentAsString();
            }
            default: {
                UUID id = UUID.randomUUID();
                MockHttpSession owner = ownerSession(id, Map.of("t1", "Jane Traveler"));
                when(client.result(id)).thenReturn(Optional.of(fixture(p.arg())));
                String path = p.kind() == Kind.PRINT ? "/plans/" + id + "/print" : "/plans/" + id;
                return mvc.perform(get(path).session(owner).with(remoteAddr(IP))).andReturn().getResponse().getContentAsString();
            }
        }
    }

    @ParameterizedTest(name = "{0}")
    @MethodSource("pages")
    void pageIsCspAndArtSafe(Page page) throws Exception {
        String html = render(page);
        assertFalse(html.isBlank(), "empty response");
        assertSafe(page.label(), html);
        if (page.kind() == Kind.PRINT) {
            assertFalse(Pattern.compile("<svg\\b", Pattern.CASE_INSENSITIVE).matcher(html).find(),
                    "print page must have no <svg>");
            assertFalse(Pattern.compile("<img\\b", Pattern.CASE_INSENSITIVE).matcher(html).find(),
                    "print page must have no <img>");
        }
    }

    /** The rendered pages used by the safety checks must really be the pages (not an empty shell). */
    @Test
    void landingRendersSvgArtSoTheSvgRuleIsExercised() throws Exception {
        String html = render(new Page("landing", Kind.GET, "/"));
        assertTrue(SVG_TAG.matcher(html).find(), "landing is expected to inline SVG art");
    }

    static void assertSafe(String label, String html) {
        assertFalse(INLINE_SCRIPT.matcher(html).find(), label + ": inline <script>");
        assertFalse(STYLE_ATTR.matcher(html).find(), label + ": style attribute");
        assertFalse(html.toLowerCase(Locale.ROOT).contains("<style"), label + ": <style> element");
        assertFalse(HANDLER.matcher(html).find(), label + ": inline event handler");
        assertFalse(EMBEDS.matcher(html).find(), label + ": iframe/object/embed/foreignObject");
        assertSameOrigin(label, html, SCRIPT_TAG, "src");
        assertSameOrigin(label, html, LINK_TAG, "href");
        assertSameOrigin(label, html, IMG_TAG, "src");
        Matcher svg = SVG_TAG.matcher(html);
        while (svg.find()) {
            String tag = svg.group();
            boolean hidden = Pattern.compile("\\baria-hidden\\s*=\\s*\"true\"", Pattern.CASE_INSENSITIVE).matcher(tag).find();
            boolean labelled = Pattern.compile("\\brole\\s*=\\s*\"img\"", Pattern.CASE_INSENSITIVE).matcher(tag).find()
                    && Pattern.compile("\\baria-label\\s*=\\s*\"[^\"]+\"", Pattern.CASE_INSENSITIVE).matcher(tag).find();
            assertTrue(hidden || labelled, label + ": svg without aria-hidden or role=img+aria-label: " + tag);
        }
    }

    private static void assertSameOrigin(String label, String html, Pattern tagPattern, String attr) {
        Pattern a = Pattern.compile("\\b" + attr + "\\s*=\\s*(\"([^\"]*)\"|'([^']*)')", Pattern.CASE_INSENSITIVE);
        Matcher t = tagPattern.matcher(html);
        while (t.find()) {
            Matcher m = a.matcher(t.group());
            if (m.find()) {
                String v = m.group(2) != null ? m.group(2) : m.group(3);
                // "data:," is the empty favicon in layout.html (no network request, no content).
                assertTrue(v.equals("data:,") || (v.startsWith("/") && !v.startsWith("//")), label + ": non same-origin " + attr + "=" + v);
            } else if (attr.equals("src")) {
                // <script> without src is caught earlier; an <img> without src is harmless
                assertFalse(tagPattern == SCRIPT_TAG, label + ": script without src");
            }
        }
    }

    // ---- file scan over the shipped templates and static assets ----

    private static final Path RES = Path.of("src", "main", "resources");

    private static List<Path> files(String dir, String... extensions) throws IOException {
        Path root = RES.resolve(dir);
        assertTrue(Files.isDirectory(root), "missing " + root.toAbsolutePath());
        try (Stream<Path> s = Files.walk(root)) {
            return s.filter(Files::isRegularFile)
                    .filter(p -> {
                        String n = p.getFileName().toString().toLowerCase(Locale.ROOT);
                        for (String e : extensions) {
                            if (n.endsWith(e)) {
                                return true;
                            }
                        }
                        return false;
                    }).sorted().collect(Collectors.toList());
        }
    }

    private static List<Path> both(String ext) throws IOException {
        List<Path> all = new ArrayList<>(files("templates", ext));
        all.addAll(files("static", ext));
        return all;
    }

    private static String read(Path p) throws IOException {
        return Files.readString(p);
    }

    @Test
    void noStyleAttributesOrStyleElementsInHtmlAndSvgFiles() throws Exception {
        List<Path> all = new ArrayList<>(both(".html"));
        all.addAll(both(".svg"));
        assertFalse(all.isEmpty());
        for (Path p : all) {
            String s = read(p).toLowerCase(Locale.ROOT);
            assertFalse(Pattern.compile("\\sstyle\\s*=").matcher(s).find(), "style= in " + p);
            // plan-print.html carries the one PDF-only element (A4.9.2: the pdf=true path is not a browser page).
            if (p.getFileName().toString().equals("plan-print.html")) {
                s = s.replace("<style th:if=\"${pdf}\" th:utext=\"${pdfcss}\"></style>", "");
            }
            assertFalse(s.contains("<style"), "<style in " + p);
        }
    }

    @Test
    void svgFilesHaveNoScriptsOrExternalReferences() throws Exception {
        List<Path> svgs = both(".svg");
        assertFalse(svgs.isEmpty(), "expected at least the two illustration SVGs");
        for (Path p : svgs) {
            String s = read(p).toLowerCase(Locale.ROOT);
            assertFalse(s.contains("<script"), "<script in " + p);
            assertFalse(s.contains("href=\"http") || s.contains("href='http"), "external href in " + p);
            assertFalse(s.contains("xlink:href"), "xlink:href in " + p);
            assertFalse(s.contains("<foreignobject"), "foreignObject in " + p);
        }
    }

    @Test
    void cssFilesImportNothingAndLoadNothingExternal() throws Exception {
        List<Path> css = both(".css");
        assertFalse(css.isEmpty());
        for (Path p : css) {
            String s = read(p).toLowerCase(Locale.ROOT);
            assertFalse(s.contains("@import"), "@import in " + p);
            assertFalse(Pattern.compile("url\\(\\s*[\"']?\\s*(https?:)?//").matcher(s).find(), "external url( in " + p);
            assertFalse(s.contains("url(http"), "url(http in " + p);
        }
    }

    @Test
    void scriptsInTemplatesAreAlwaysExternalAndSameOrigin() throws Exception {
        for (Path p : both(".html")) {
            String s = read(p);
            Matcher m = SCRIPT_TAG.matcher(s);
            while (m.find()) {
                String tag = m.group();
                assertTrue(Pattern.compile("\\b(th:)?src\\s*=", Pattern.CASE_INSENSITIVE).matcher(tag).find(),
                        "inline script in " + p + ": " + tag);
            }
        }
    }
}
