package com.travelagent.web.security;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import org.junit.jupiter.api.Test;

class HtmlSanitizerServiceTest {

    private final HtmlSanitizerService svc = new HtmlSanitizerService();

    @Test
    void rendersBasicMarkdown() {
        String html = svc.markdownToSafeHtml("Hello **bold** and *em*\n\n- one\n- two");
        assertTrue(html.contains("<strong>bold</strong>"), html);
        assertTrue(html.contains("<em>em</em>"), html);
        assertTrue(html.contains("<li>one</li>"), html);
    }

    @Test
    void rawHtmlIsEscapedOrStripped() {
        String html = svc.markdownToSafeHtml("a <script>alert(1)</script> b <img src=x onerror=alert(2)> c");
        assertFalse(html.toLowerCase().contains("<script"), html);
        assertFalse(html.toLowerCase().contains("<img"), html);
        assertFalse(html.contains("onerror=alert(2)>"), html);
    }

    @Test
    void javascriptLinksAreDropped() {
        String html = svc.markdownToSafeHtml("[click](javascript:alert(1)) and [data](data:text/html;base64,AAAA)");
        assertFalse(html.toLowerCase().contains("javascript:"), html);
        assertFalse(html.toLowerCase().contains("data:text"), html);
    }

    @Test
    void httpsLinksGetSafeRelAndTarget() {
        String html = svc.markdownToSafeHtml("[ok](https://example.com/page)");
        assertTrue(html.contains("href=\"https://example.com/page\""), html);
        // the sanitizer decides the order of the rel tokens; assert the set, not the order
        for (String token : new String[] {"noopener", "noreferrer", "nofollow"}) {
            assertTrue(html.matches("(?s).*rel=\"[^\"]*\\b" + token + "\\b[^\"]*\".*"), token + " missing in " + html);
        }
        assertTrue(html.contains("target=\"_blank\""), html);
    }

    @Test
    void disallowedTagsAreRemoved() {
        String html = svc.markdownToSafeHtml("<iframe src=\"https://evil.example\"></iframe><style>*{}</style>text");
        assertFalse(html.toLowerCase().contains("<iframe"), html);
        assertFalse(html.toLowerCase().contains("<style"), html);
        assertTrue(html.contains("text"));
    }

    @Test
    void nullAndBlankGiveEmptyString() {
        assertEquals("", svc.markdownToSafeHtml(null));
        assertEquals("", svc.markdownToSafeHtml("   "));
    }
}
