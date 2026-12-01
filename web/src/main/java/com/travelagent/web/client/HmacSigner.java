package com.travelagent.web.client;

import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.time.Clock;
import java.util.Base64;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.UUID;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

/**
 * HMAC-SHA256 request signing (contract section 4.1).
 *
 * <pre>
 * canonical = METHOD \n PATH_AND_QUERY \n TIMESTAMP \n NONCE \n lowercase-hex(SHA-256(body))
 * signature = base64(HMAC_SHA256(secret_utf8, canonical))
 * </pre>
 */
public final class HmacSigner {

    public static final String H_KEY_ID = "X-TA-Key-Id";
    public static final String H_TIMESTAMP = "X-TA-Timestamp";
    public static final String H_NONCE = "X-TA-Nonce";
    public static final String H_SIGNATURE = "X-TA-Signature";

    private final String keyId;
    private final byte[] secret;
    private final Clock clock;

    public HmacSigner(String keyId, String secret, Clock clock) {
        this.keyId = keyId;
        this.secret = secret.getBytes(StandardCharsets.UTF_8);
        this.clock = clock;
    }

    public static String bodySha256Hex(byte[] body) {
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            return HexFormat.of().formatHex(md.digest(body == null ? new byte[0] : body));
        } catch (GeneralSecurityException e) {
            throw new IllegalStateException("SHA-256 unavailable", e);
        }
    }

    public static String canonical(String method, String pathAndQuery, String timestamp, String nonce, byte[] body) {
        return method.toUpperCase(java.util.Locale.ROOT) + "\n"
                + pathAndQuery + "\n"
                + timestamp + "\n"
                + nonce + "\n"
                + bodySha256Hex(body);
    }

    public String signature(String canonical) {
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(secret, "HmacSHA256"));
            return Base64.getEncoder().encodeToString(mac.doFinal(canonical.getBytes(StandardCharsets.UTF_8)));
        } catch (GeneralSecurityException e) {
            throw new IllegalStateException("HMAC unavailable", e);
        }
    }

    /** Headers for a request being sent now. */
    public Map<String, String> sign(String method, String pathAndQuery, byte[] body) {
        return sign(method, pathAndQuery, body,
                Long.toString(clock.instant().getEpochSecond()), UUID.randomUUID().toString());
    }

    /** Deterministic variant used by tests and shared vectors. */
    public Map<String, String> sign(String method, String pathAndQuery, byte[] body, String timestamp, String nonce) {
        String canonical = canonical(method, pathAndQuery, timestamp, nonce, body);
        Map<String, String> headers = new LinkedHashMap<>();
        headers.put(H_KEY_ID, keyId);
        headers.put(H_TIMESTAMP, timestamp);
        headers.put(H_NONCE, nonce);
        headers.put(H_SIGNATURE, signature(canonical));
        return headers;
    }
}
