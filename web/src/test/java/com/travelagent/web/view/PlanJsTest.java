package com.travelagent.web.view;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayDeque;
import java.util.Deque;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import org.junit.jupiter.api.Test;

/** Static checks on static/js/plan.js: browser-only ticks, guarded storage, and no network calls at all. */
class PlanJsTest {

    private static String source() throws IOException {
        return Files.readString(Path.of("src", "main", "resources", "static", "js", "plan.js"));
    }

    /** Source without comments, string literals and regex quantifiers, so braces can be matched. */
    private static String code() throws IOException {
        String s = source().replaceAll("(?s)/\\*.*?\\*/", "").replaceAll("(?m)//.*$", "");
        s = s.replaceAll("\\{\\d+,\\d+}", "");
        return s.replaceAll("'[^'\\n]*'", "''").replaceAll("\"[^\"\\n]*\"", "\"\"");
    }

    @Test
    void ticksAreStoredInLocalStorageUnderAPrefixedKey() throws IOException {
        String s = source();
        assertTrue(s.contains("'ta.visa.'"));
        assertTrue(s.contains("localStorage"));
        assertTrue(s.contains("input.visa-doc[data-doc-key]"));
        assertTrue(s.contains("data-clear-ticks"));
        assertTrue(s.contains("30 * 24 * 60 * 60 * 1000"), "entries older than 30 days are purged");
        assertTrue(s.contains("^[A-Za-z0-9_.:-]{1,160}$"), "key validated before use");
    }

    @Test
    void everyStorageAccessIsInsideATryBlockWithACatch() throws IOException {
        String c = code();
        Matcher m = Pattern.compile("localStorage|\\.getItem\\(|\\.setItem\\(|\\.removeItem\\(|\\.key\\(|\\.length").matcher(c);
        int checked = 0;
        while (m.find()) {
            if (m.group().equals(".length") && !c.substring(Math.max(0, m.start() - 8), m.start()).contains("st")) {
                continue;
            }
            assertTrue(insideTry(c, m.start()), "unguarded storage access at: " + c.substring(Math.max(0, m.start() - 40),
                    Math.min(c.length(), m.end() + 20)));
            checked++;
        }
        assertTrue(checked >= 6, "expected several guarded accesses, found " + checked);
        // every try has a catch
        assertTrue(count(c, "try {") <= count(c, "catch ("));
    }

    private static boolean insideTry(String c, int pos) {
        Deque<Boolean> stack = new ArrayDeque<>();
        for (int i = 0; i < pos; i++) {
            char ch = c.charAt(i);
            if (ch == '{') {
                stack.push(c.substring(Math.max(0, i - 4), i).matches("(?s).*try\\s?"));
            } else if (ch == '}' && !stack.isEmpty()) {
                stack.pop();
            }
        }
        return stack.stream().anyMatch(b -> b);
    }

    @Test
    void noNetworkApiIsUsed() throws IOException {
        String c = code().toLowerCase(Locale.ROOT);
        for (String banned : new String[] {"fetch(", "xmlhttprequest", "sendbeacon", "websocket", "eventsource", "new image",
                ".src =", "importscripts", "eval(", "new function", "document.write", "innerhtml", "<form", ".submit("}) {
            assertFalse(c.contains(banned), banned);
        }
    }

    @Test
    void ticksStoreNoPersonalDataOnlyAFlagAndATimestamp() throws IOException {
        String s = source();
        assertTrue(s.contains("'1:' + Date.now()"));
        assertFalse(s.contains("textContent") || s.contains("innerText"), "no label text is read or stored");
    }

    private static int count(String hay, String needle) {
        int n = 0;
        for (int i = hay.indexOf(needle); i >= 0; i = hay.indexOf(needle, i + needle.length())) {
            n++;
        }
        return n;
    }
}
