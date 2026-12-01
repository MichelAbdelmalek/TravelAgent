package com.travelagent.web.export;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;

import java.io.IOException;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.atomic.AtomicBoolean;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.test.context.ActiveProfiles;

/** The PDF renderer must never fetch remote resources named in (model-written) content. */
@SpringBootTest
@ActiveProfiles("test")
class PdfExporterSsrfTest {

    @Autowired
    private PdfExporter exporter;

    @Test
    void remoteImagesAndStylesheetsAreNeverFetched() throws Exception {
        try (ServerSocket server = new ServerSocket(0, 5, InetAddress.getLoopbackAddress())) {
            AtomicBoolean contacted = new AtomicBoolean(false);
            server.setSoTimeout(1500);
            Thread listener = new Thread(() -> {
                try {
                    server.accept().close();
                    contacted.set(true);
                } catch (IOException ignored) {
                    // timeout: nobody connected
                }
            });
            listener.start();

            String base = "http://127.0.0.1:" + server.getLocalPort();
            String html = "<!DOCTYPE html><html xmlns=\"http://www.w3.org/1999/xhtml\"><head><title>t</title>"
                    + "<link rel=\"stylesheet\" href=\"" + base + "/evil.css\"/></head>"
                    + "<body><p>hello</p><img src=\"" + base + "/pixel.png\"/>"
                    + "<img src=\"http://169.254.169.254/latest/meta-data/\"/></body></html>";

            byte[] pdf = exporter.renderHtml(html);
            listener.join(2500);

            assertEquals("%PDF", new String(pdf, 0, 4, StandardCharsets.US_ASCII));
            assertFalse(contacted.get(), "the renderer opened a connection to a remote resource");
        }
    }
}
