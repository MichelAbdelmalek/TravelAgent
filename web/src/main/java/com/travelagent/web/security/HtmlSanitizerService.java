package com.travelagent.web.security;

import org.commonmark.parser.Parser;
import org.commonmark.renderer.html.HtmlRenderer;
import org.owasp.html.HtmlPolicyBuilder;
import org.owasp.html.PolicyFactory;
import org.springframework.stereotype.Component;

/**
 * Renders model-written Markdown as safe HTML. Two layers: CommonMark with raw HTML escaped and unsafe URLs
 * dropped, then the OWASP HTML sanitizer with a small allow-list. Only used for long-text fields
 * (summaries and details); everything else is rendered with th:text.
 */
@Component
public class HtmlSanitizerService {

    private static final int MAX_INPUT = 20_000;

    private final Parser parser = Parser.builder().build();
    private final HtmlRenderer renderer = HtmlRenderer.builder()
            .escapeHtml(true)
            .sanitizeUrls(true)
            .build();
    private final PolicyFactory policy = new HtmlPolicyBuilder()
            .allowElements("p", "ul", "ol", "li", "strong", "em", "code", "br", "h4", "h5", "a")
            .allowUrlProtocols("http", "https")
            .allowAttributes("href").onElements("a")
            .requireRelsOnLinks("noopener", "noreferrer", "nofollow")
            .toFactory();

    public String markdownToSafeHtml(String markdown) {
        if (markdown == null || markdown.isBlank()) {
            return "";
        }
        String input = markdown.length() > MAX_INPUT ? markdown.substring(0, MAX_INPUT) : markdown;
        String html = renderer.render(parser.parse(input));
        String safe = policy.sanitize(html);
        // The sanitizer output only contains our allow-listed tags, and literal "<a " in text is escaped,
        // so this targeted rewrite is safe and makes every link open in a new tab.
        return safe.replace("<a ", "<a target=\"_blank\" ");
    }

    /** Template alias: {@code ${md.toHtml(text)}}. */
    public String toHtml(String markdown) {
        return markdownToSafeHtml(markdown);
    }
}
