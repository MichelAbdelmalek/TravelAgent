package com.travelagent.web.export;

import com.openhtmltopdf.pdfboxout.PdfRendererBuilder;
import com.travelagent.web.contract.PlanResult;
import com.travelagent.web.view.PlanViewSupport;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.core.io.ClassPathResource;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ResponseStatusException;
import org.thymeleaf.context.Context;
import org.thymeleaf.spring6.SpringTemplateEngine;

/**
 * Renders the print template to PDF with openhtmltopdf. SSRF defence: the URI resolver refuses EVERY external
 * resource (no http, https, file or classpath fetches), so model-written content can never make the server
 * issue a request. All CSS is inlined into the document.
 */
@Component
public class PdfExporter {

    private static final Logger log = LoggerFactory.getLogger(PdfExporter.class);
    static final int MAX_HTML_BYTES = 2 * 1024 * 1024;

    private final SpringTemplateEngine engine;
    private final PlanViewSupport support;
    private final String css;

    public PdfExporter(SpringTemplateEngine engine, PlanViewSupport support) {
        this.engine = engine;
        this.support = support;
        this.css = loadCss();
    }

    public byte[] render(PlanResult plan, Map<String, String> names, UUID jobId) {
        Context ctx = new Context(Locale.ENGLISH);
        ctx.setVariables(support.variables(plan, names, jobId));
        ctx.setVariable("pdf", Boolean.TRUE);
        ctx.setVariable("printView", Boolean.TRUE);
        ctx.setVariable("pdfCss", css);
        String html = engine.process("plan-print", ctx);
        return renderHtml(html);
    }

    /** Package-visible for tests: renders arbitrary XHTML with the locked-down resolver. */
    byte[] renderHtml(String html) {
        if (html.getBytes(StandardCharsets.UTF_8).length > MAX_HTML_BYTES) {
            throw new ResponseStatusException(HttpStatus.PAYLOAD_TOO_LARGE, "Plan too large for PDF export");
        }
        try (ByteArrayOutputStream out = new ByteArrayOutputStream()) {
            PdfRendererBuilder builder = new PdfRendererBuilder();
            builder.useFastMode();
            // Refuse every external resource: returning null means "cannot resolve", so nothing is fetched.
            builder.useUriResolver((baseUri, uri) -> null);
            builder.withHtmlContent(html, null);
            builder.toStream(out);
            builder.run();
            return out.toByteArray();
        } catch (IOException | RuntimeException e) {
            log.warn("pdf rendering failed: {}", e.getClass().getSimpleName());
            throw new ResponseStatusException(HttpStatus.INTERNAL_SERVER_ERROR, "PDF rendering failed");
        }
    }

    private static String loadCss() {
        try (InputStream in = new ClassPathResource("static/css/print.css").getInputStream()) {
            return new String(in.readAllBytes(), StandardCharsets.UTF_8);
        } catch (IOException e) {
            return "";
        }
    }
}
