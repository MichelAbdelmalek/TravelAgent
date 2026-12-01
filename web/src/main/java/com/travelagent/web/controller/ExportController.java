package com.travelagent.web.controller;

import com.travelagent.web.contract.PlanResult;
import com.travelagent.web.export.JsonExporter;
import com.travelagent.web.export.MarkdownExporter;
import com.travelagent.web.export.PdfExporter;
import com.travelagent.web.session.JobOwnershipRegistry.OwnedJob;
import jakarta.servlet.http.HttpSession;
import java.nio.charset.StandardCharsets;
import java.time.Clock;
import java.time.LocalDate;
import java.time.format.DateTimeFormatter;
import org.springframework.http.CacheControl;
import org.springframework.http.ContentDisposition;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.stereotype.Controller;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;

/** Downloads: Markdown, JSON and PDF. All routes enforce ownership. */
@Controller
public class ExportController {

    private static final DateTimeFormatter STAMP = DateTimeFormatter.ofPattern("yyyyMMdd");

    private final PlanAccess access;
    private final PlanLoader loader;
    private final MarkdownExporter markdown;
    private final JsonExporter json;
    private final PdfExporter pdf;
    private final Clock clock;

    public ExportController(PlanAccess access, PlanLoader loader, MarkdownExporter markdown, JsonExporter json,
                            PdfExporter pdf, Clock clock) {
        this.access = access;
        this.loader = loader;
        this.markdown = markdown;
        this.json = json;
        this.pdf = pdf;
        this.clock = clock;
    }

    @GetMapping("/plans/{id}/export.md")
    public ResponseEntity<byte[]> markdown(@PathVariable String id, HttpSession session) {
        OwnedJob job = access.require(id, session);
        PlanResult plan = finished(job);
        return download(markdown.export(plan, job.refToName()).getBytes(StandardCharsets.UTF_8),
                new MediaType("text", "markdown", StandardCharsets.UTF_8), "md");
    }

    @GetMapping("/plans/{id}/export.json")
    public ResponseEntity<byte[]> json(@PathVariable String id, HttpSession session) {
        OwnedJob job = access.require(id, session);
        PlanResult plan = finished(job);
        return download(json.export(plan, job.refToName()).getBytes(StandardCharsets.UTF_8),
                MediaType.APPLICATION_JSON, "json");
    }

    @GetMapping("/plans/{id}/export.pdf")
    public ResponseEntity<byte[]> pdf(@PathVariable String id, HttpSession session) {
        OwnedJob job = access.require(id, session);
        PlanResult plan = finished(job);
        return download(pdf.render(plan, job.refToName(), job.jobId()), MediaType.APPLICATION_PDF, "pdf");
    }

    private PlanResult finished(OwnedJob job) {
        return loader.load(job).orElseThrow(ResourceNotFoundException::new);
    }

    private ResponseEntity<byte[]> download(byte[] body, MediaType type, String extension) {
        String filename = "travel-plan-" + STAMP.format(LocalDate.now(clock)) + "." + extension;
        return ResponseEntity.ok()
                .contentType(type)
                .header(HttpHeaders.CONTENT_DISPOSITION,
                        ContentDisposition.attachment().filename(filename).build().toString())
                .cacheControl(CacheControl.noStore())
                .header("X-Content-Type-Options", "nosniff")
                .body(body);
    }
}
