package com.travelagent.web.client;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assumptions.assumeTrue;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.Base64;
import java.util.HexFormat;
import java.util.Map;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import org.junit.jupiter.api.Test;

class HmacSignerTest {

    private static final String SECRET = "unit-test-secret-unit-test-secret-0123456789";
    private final Clock clock = Clock.fixed(Instant.parse("2026-11-30T10:15:00Z"), ZoneOffset.UTC);

    @Test
    void canonicalStringHasFiveLinesAndNoTrailingNewline() {
        byte[] body = "{\"a\":1}".getBytes(StandardCharsets.UTF_8);
        String canonical = HmacSigner.canonical("post", "/v1/plans", "1700000000", "nonce-1", body);
        String[] lines = canonical.split("\n", -1);
        assertEquals(5, lines.length);
        assertEquals("POST", lines[0]);
        assertEquals("/v1/plans", lines[1]);
        assertEquals("1700000000", lines[2]);
        assertEquals("nonce-1", lines[3]);
        assertEquals(HmacSigner.bodySha256Hex(body), lines[4]);
    }

    @Test
    void emptyBodyHashesTheEmptyString() {
        assertEquals("e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
                HmacSigner.bodySha256Hex(new byte[0]));
        assertEquals(HmacSigner.bodySha256Hex(new byte[0]), HmacSigner.bodySha256Hex(null));
    }

    @Test
    void signatureMatchesIndependentHmacComputation() throws Exception {
        HmacSigner signer = new HmacSigner("k1", SECRET, clock);
        byte[] body = "{}".getBytes(StandardCharsets.UTF_8);
        Map<String, String> h = signer.sign("POST", "/v1/plans", body, "1700000000", "n-1");

        String canonical = "POST\n/v1/plans\n1700000000\nn-1\n" + HexFormat.of().formatHex(
                java.security.MessageDigest.getInstance("SHA-256").digest(body));
        Mac mac = Mac.getInstance("HmacSHA256");
        mac.init(new SecretKeySpec(SECRET.getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
        String expected = Base64.getEncoder().encodeToString(mac.doFinal(canonical.getBytes(StandardCharsets.UTF_8)));

        assertEquals(expected, h.get(HmacSigner.H_SIGNATURE));
        assertEquals("k1", h.get(HmacSigner.H_KEY_ID));
        assertEquals("1700000000", h.get(HmacSigner.H_TIMESTAMP));
        assertEquals("n-1", h.get(HmacSigner.H_NONCE));
    }

    @Test
    void timestampComesFromTheClock() {
        HmacSigner signer = new HmacSigner("k1", SECRET, clock);
        Map<String, String> h = signer.sign("GET", "/v1/plans/x", new byte[0]);
        assertEquals(Long.toString(Instant.parse("2026-11-30T10:15:00Z").getEpochSecond()), h.get(HmacSigner.H_TIMESTAMP));
    }

    /** Shared vectors (contracts/test-vectors/hmac.json) are used when the contracts folder is present. */
    @Test
    void sharedVectors() throws Exception {
        Path file = Path.of("..", "contracts", "test-vectors", "hmac.json");
        assumeTrue(Files.exists(file), "shared HMAC vectors not available");
        JsonNode root = new ObjectMapper().readTree(Files.readAllBytes(file));
        JsonNode vectors = root.isArray() ? root : root.path("vectors");
        assumeTrue(vectors.isArray() && vectors.size() > 0, "no vectors found");
        for (JsonNode v : vectors) {
            HmacSigner signer = new HmacSigner("k1", v.get("secret").asText(), clock);
            byte[] body = v.path("body").asText("").getBytes(StandardCharsets.UTF_8);
            String canonical = HmacSigner.canonical(v.get("method").asText(), v.get("path").asText(),
                    v.get("timestamp").asText(), v.get("nonce").asText(), body);
            if (v.has("expected_body_sha256")) {
                assertEquals(v.get("expected_body_sha256").asText(), HmacSigner.bodySha256Hex(body));
            }
            if (v.has("expected_canonical")) {
                assertEquals(v.get("expected_canonical").asText(), canonical);
            }
            assertEquals(v.get("expected_signature").asText(), signer.signature(canonical));
        }
    }
}
