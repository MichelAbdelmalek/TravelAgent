package com.travelagent.web.view;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.stream.Stream;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;

/**
 * Recomputes the WCAG 2.x contrast pairs of docs/process/PLAN_AMENDMENT_UI.md A4.2.4 from the first :root block of app.css,
 * so a token edit that breaks accessibility fails the build (A4.9.3).
 */
class TokenContrastTest {

    /** The hero horizon colour is a gradient stop in art.html, not a token. */
    /** --ta-white lives in the second :root block (U1 additions), so white is a literal here. */
    private static final String WHITE = "#FFFFFF";
    private static final String HERO_HORIZON = "#F1E2D2";

    private static Map<String, String> tokens;

    @BeforeAll
    static void loadTokens() throws IOException {
        String css;
        try (InputStream in = TokenContrastTest.class.getResourceAsStream("/static/css/app.css")) {
            assertNotNull(in, "static/css/app.css not on the classpath");
            css = new String(in.readAllBytes(), StandardCharsets.UTF_8);
        }
        int start = css.indexOf(":root");
        assertTrue(start >= 0, "no :root block");
        int open = css.indexOf('{', start);
        int close = css.indexOf('}', open);
        String block = css.substring(open + 1, close);
        tokens = new TreeMap<>();
        Matcher m = Pattern.compile("(--ta-[a-z0-9-]+)\\s*:\\s*(#[0-9A-Fa-f]{6})\\b").matcher(block);
        while (m.find()) {
            tokens.putIfAbsent(m.group(1), m.group(2));
        }
        assertTrue(tokens.size() >= 30, "token parse looks wrong: " + tokens.keySet());
    }

    private static int[] rgb(String hex) {
        return new int[] {Integer.parseInt(hex.substring(1, 3), 16), Integer.parseInt(hex.substring(3, 5), 16),
                Integer.parseInt(hex.substring(5, 7), 16)};
    }

    private static double channel(int v) {
        double c = v / 255.0;
        return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
    }

    private static double luminance(String hex) {
        int[] c = rgb(hex);
        return 0.2126 * channel(c[0]) + 0.7152 * channel(c[1]) + 0.0722 * channel(c[2]);
    }

    static double ratio(String a, String b) {
        double la = luminance(a);
        double lb = luminance(b);
        return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
    }

    /** A token name (--ta-...) or a literal hex colour. */
    private static String color(String ref) {
        if (ref.startsWith("#")) {
            return ref;
        }
        String v = tokens.get(ref);
        assertNotNull(v, "token " + ref + " missing from the first :root block");
        return v;
    }

    private static void check(double min, String fg, String... backgrounds) {
        for (String bg : backgrounds) {
            double r = ratio(color(fg), color(bg));
            assertTrue(r >= min, String.format("%s on %s = %.2f (< %.1f)", fg, bg, r, min));
        }
    }

    @Test
    void formulaMatchesThePlanValues() {
        assertEquals(15.48, ratio(color("--ta-ink"), color("--ta-paper")), 0.05);
        assertEquals(16.85, ratio(color("--ta-ink"), color("--ta-card")), 0.05);
        assertEquals(21.0, ratio("#000000", "#FFFFFF"), 0.001);
    }

    @Test
    void bodyTextPairsMeetAa() {
        check(4.5, "--ta-ink", "--ta-paper", "--ta-card");
        check(4.5, "--ta-ink-2", "--ta-paper", "--ta-card", "--ta-raised", HERO_HORIZON);
        check(4.5, "--ta-ink-3", "--ta-paper", "--ta-card", "--ta-raised");
        check(4.5, "--ta-paper", "--ta-ink");
    }

    @Test
    void accentPairsMeetAa() {
        check(4.5, WHITE, "--ta-accent", "--ta-accent-hover");
        check(4.5, "--ta-accent", "--ta-card", "--ta-paper");
        check(4.5, "--ta-accent-ink", "--ta-accent-wash");
    }

    @Test
    void semanticInksOnTheirWashesMeetAa() {
        for (String s : List.of("ok", "info", "sea", "warn", "danger", "neutral")) {
            check(4.5, "--ta-" + s + "-ink", "--ta-" + s + "-wash");
        }
        check(4.5, WHITE, "--ta-noadm-bg");
        check(4.5, "--ta-danger-ink", "--ta-card");
    }

    @Test
    void nonTextPairsMeet3To1() {
        check(3.0, "--ta-line-strong", "--ta-card", "--ta-paper");
        for (String bar : List.of("--ta-bar-ink", "--ta-bar-ok", "--ta-bar-warn", "--ta-bar-danger", "--ta-bar-neutral")) {
            check(3.0, bar, "--ta-raised");
        }
    }

    @Test
    void starIconIsReadableOnCard() {
        check(4.5, "--ta-star", "--ta-card");
    }

    @Test
    void ink3OnSunkStaysBannedBecauseItFailsAa() {
        double r = ratio(color("--ta-ink-3"), color("--ta-sunk"));
        assertTrue(r < 4.5, "ink-3 on sunk is documented as failing (A4.2.4); got " + r);
    }

    @Test
    void noFooterRuleUsesInk3() throws IOException {
        Path dir = Path.of("src", "main", "resources", "static", "css");
        assertTrue(Files.isDirectory(dir), "missing " + dir.toAbsolutePath());
        Pattern banned = Pattern.compile("(?<![-\\w])color\\s*:\\s*var\\(\\s*--ta-ink-3\\s*\\)");
        try (Stream<Path> s = Files.list(dir)) {
            for (Path p : s.filter(f -> f.toString().endsWith(".css")).sorted().toList()) {
                String css = Files.readString(p).replaceAll("(?s)/\\*.*?\\*/", "");
                for (String rule : css.split("\\}")) {
                    int brace = rule.indexOf('{');
                    if (brace < 0) {
                        continue;
                    }
                    String selector = rule.substring(0, brace);
                    String body = rule.substring(brace + 1);
                    if (selector.contains(".ta-footer")) {
                        assertFalse(banned.matcher(body).find(),
                                p.getFileName() + ": .ta-footer rule uses ink-3 (fails on sunk): " + selector.trim());
                    }
                }
            }
        }
    }
}
