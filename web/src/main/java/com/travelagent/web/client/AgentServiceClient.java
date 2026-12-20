package com.travelagent.web.client;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.travelagent.web.contract.ApiError;
import com.travelagent.web.contract.Capabilities;
import com.travelagent.web.contract.FareBookLink;
import com.travelagent.web.contract.PasteEntryRequest;
import com.travelagent.web.contract.PasteEntryResult;
import com.travelagent.web.contract.PasteVisaRequest;
import com.travelagent.web.contract.PasteVisaResult;
import com.travelagent.web.contract.PlanAccepted;
import com.travelagent.web.contract.PlanAnswer;
import com.travelagent.web.contract.PlanRequest;
import com.travelagent.web.contract.PlanResult;
import com.travelagent.web.contract.PlanStatus;
import java.io.IOException;
import java.time.Duration;
import java.time.Instant;
import java.util.Optional;
import java.util.UUID;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.HttpMethod;
import org.springframework.http.MediaType;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;

/**
 * Client for the agent service. Bodies are serialized here (so the signing interceptor signs exactly the
 * bytes sent) and are never logged. POST is never retried; GET/DELETE are retried twice on connect errors,
 * 502 and 503.
 */
public class AgentServiceClient {

    private static final Logger log = LoggerFactory.getLogger(AgentServiceClient.class);
    private static final int MAX_RESPONSE_BYTES = 8 * 1024 * 1024;
    private static final int MAX_RETRIES = 2;
    private static final Duration CAPABILITIES_TTL = Duration.ofMinutes(5);

    private final RestClient rest;
    private final ObjectMapper mapper;

    private volatile Capabilities cachedCapabilities;
    private volatile Instant capabilitiesFetchedAt = Instant.EPOCH;

    public AgentServiceClient(RestClient rest, ObjectMapper mapper) {
        this.rest = rest;
        this.mapper = mapper;
    }

    /** POST /v1/plans */
    public PlanAccepted submit(PlanRequest request) {
        byte[] body;
        try {
            body = mapper.writeValueAsBytes(request);
        } catch (IOException e) {
            throw new AgentServiceException("Could not serialize request", e);
        }
        Raw raw = call(HttpMethod.POST, "/v1/plans", body, false);
        if (raw.status() != 202 && raw.status() != 200 && raw.status() != 201) {
            throw mapError(raw);
        }
        return parse(raw, PlanAccepted.class);
    }

    /** POST /v1/paste/visa (contract 1.13). Never retried; the pasted text is never logged and never kept here. */
    public PasteVisaResult pasteVisa(PasteVisaRequest request) {
        byte[] body;
        try {
            body = mapper.writeValueAsBytes(request);
        } catch (IOException e) {
            throw new AgentServiceException("Could not serialize paste", e);
        }
        Raw raw = call(HttpMethod.POST, "/v1/paste/visa", body, false);
        if (raw.status() != 200) {
            throw mapError(raw);
        }
        return parse(raw, PasteVisaResult.class);
    }

    /**
     * POST /v1/plans/{id}/visa/paste (contract 1.14). Never retried; the pasted text and address are never logged and never
     * kept here. 404 maps to NotFound, 409 (the plan is not finished) to Conflict.
     */
    public PasteEntryResult pasteEntry(UUID jobId, PasteEntryRequest request) {
        byte[] body;
        try {
            body = mapper.writeValueAsBytes(request);
        } catch (IOException e) {
            throw new AgentServiceException("Could not serialize paste", e);
        }
        Raw raw = call(HttpMethod.POST, "/v1/plans/" + jobId + "/visa/paste", body, false);
        if (raw.status() == 409) {
            throw new AgentServiceException.Conflict();
        }
        if (raw.status() != 200) {
            throw mapError(raw);
        }
        return parse(raw, PasteEntryResult.class);
    }

    /**
     * POST /v1/plans/{id}/fares/{pickId}/book-link (contract 1.18). Empty JSON body, never retried. 409 (offer expired or
     * changed) maps to Conflict, 429 to RateLimited. The returned URL is never logged here.
     */
    public FareBookLink fareBookLink(UUID jobId, String pickId) {
        Raw raw = call(HttpMethod.POST, "/v1/plans/" + jobId + "/fares/" + pickId + "/book-link",
                "{}".getBytes(java.nio.charset.StandardCharsets.UTF_8), false);
        if (raw.status() == 409) {
            throw new AgentServiceException.Conflict();
        }
        if (raw.status() == 429) {
            throw new AgentServiceException.RateLimited();
        }
        if (raw.status() != 200) {
            throw mapError(raw);
        }
        return parse(raw, FareBookLink.class);
    }

    /**
     * POST /v1/plans/{id}/picks/{pickId}/replan (contract 1.21). Empty JSON body, signed, never retried. 404 maps to
     * NotFound, 429 to RateLimited; the new job is parsed from the 202 answer.
     */
    public PlanAccepted replanFromPick(UUID jobId, String pickId) {
        Raw raw = call(HttpMethod.POST, "/v1/plans/" + jobId + "/picks/" + pickId + "/replan",
                "{}".getBytes(java.nio.charset.StandardCharsets.UTF_8), false);
        if (raw.status() == 429) {
            throw new AgentServiceException.RateLimited();
        }
        if (raw.status() != 202) {
            throw mapError(raw);
        }
        return parse(raw, PlanAccepted.class);
    }

    /** GET /v1/plans/{id} */
    public PlanStatus status(UUID jobId) {
        Raw raw = call(HttpMethod.GET, "/v1/plans/" + jobId, null, true);
        if (raw.status() != 200) {
            throw mapError(raw);
        }
        return parse(raw, PlanStatus.class);
    }

    /** POST /v1/plans/{id}/answer (contract 1.10). Never retried: the first answer wins. 409 maps to Conflict. */
    public PlanStatus answer(UUID jobId, PlanAnswer answer) {
        byte[] body;
        try {
            body = mapper.writeValueAsBytes(answer);
        } catch (IOException e) {
            throw new AgentServiceException("Could not serialize answer", e);
        }
        Raw raw = call(HttpMethod.POST, "/v1/plans/" + jobId + "/answer", body, false);
        if (raw.status() == 409) {
            throw new AgentServiceException.Conflict();
        }
        if (raw.status() != 202 && raw.status() != 200) {
            throw mapError(raw);
        }
        return parse(raw, PlanStatus.class);
    }

    /** GET /v1/plans/{id}/result. 409 (not ready) yields an empty Optional. */
    public Optional<PlanResult> result(UUID jobId) {
        Raw raw = call(HttpMethod.GET, "/v1/plans/" + jobId + "/result", null, true);
        if (raw.status() == 409) {
            return Optional.empty();
        }
        if (raw.status() != 200) {
            throw mapError(raw);
        }
        return Optional.of(parse(raw, PlanResult.class));
    }

    /** DELETE /v1/plans/{id}. A 404 is treated as already deleted. */
    public void delete(UUID jobId) {
        Raw raw = call(HttpMethod.DELETE, "/v1/plans/" + jobId, null, true);
        if (raw.status() == 204 || raw.status() == 200 || raw.status() == 404) {
            return;
        }
        throw mapError(raw);
    }

    /** GET /v1/capabilities, cached for 5 minutes. Never throws: unknown capabilities are returned on failure. */
    public Capabilities capabilities() {
        Capabilities cached = cachedCapabilities;
        if (cached != null && Instant.now().isBefore(capabilitiesFetchedAt.plus(CAPABILITIES_TTL))) {
            return cached;
        }
        try {
            Raw raw = call(HttpMethod.GET, "/v1/capabilities", null, true);
            if (raw.status() == 200) {
                Capabilities fresh = parse(raw, Capabilities.class);
                cachedCapabilities = fresh;
                capabilitiesFetchedAt = Instant.now();
                return fresh;
            }
        } catch (RuntimeException e) {
            log.debug("capabilities lookup failed: {}", e.getClass().getSimpleName());
        }
        return cached != null ? cached : Capabilities.unknown();
    }

    // ------------------------------------------------------------------

    private record Raw(int status, byte[] body) {
    }

    private Raw call(HttpMethod method, String path, byte[] body, boolean retryable) {
        int attempts = retryable ? MAX_RETRIES + 1 : 1;
        AgentServiceException last = null;
        for (int attempt = 1; attempt <= attempts; attempt++) {
            try {
                RestClient.RequestBodySpec spec = rest.method(method)
                        .uri(path)
                        .accept(MediaType.APPLICATION_JSON);
                if (body != null) {
                    spec = spec.contentType(MediaType.APPLICATION_JSON).body(body);
                }
                Raw raw = spec.exchange((req, res) -> new Raw(
                        res.getStatusCode().value(),
                        res.getBody().readNBytes(MAX_RESPONSE_BYTES)));
                if (retryable && (raw.status() == 502 || raw.status() == 503) && attempt < attempts) {
                    pause(attempt);
                    continue;
                }
                return raw;
            } catch (RestClientException e) {
                // Connect failure or read timeout. The message is deliberately not propagated.
                last = new AgentServiceException.Unavailable("Agent service unreachable", e);
                if (attempt < attempts) {
                    pause(attempt);
                }
            }
        }
        throw last != null ? last : new AgentServiceException.Unavailable("Agent service unreachable", 503);
    }

    private static void pause(int attempt) {
        try {
            Thread.sleep(150L * attempt);
        } catch (InterruptedException ie) {
            Thread.currentThread().interrupt();
        }
    }

    private <T> T parse(Raw raw, Class<T> type) {
        try {
            return mapper.readValue(raw.body(), type);
        } catch (IOException e) {
            throw new AgentServiceException("Unexpected response from agent service", e);
        }
    }

    private AgentServiceException mapError(Raw raw) {
        int status = raw.status();
        if (status == 404) {
            return new AgentServiceException.NotFound();
        }
        if (status == 400) {
            ApiError err = tryParseError(raw);
            return new AgentServiceException.Validation(
                    err != null && err.error() != null ? err.error().details() : null);
        }
        if (status == 429 || status == 503 || status == 502) {
            return new AgentServiceException.Unavailable("Agent service busy (" + status + ")", status);
        }
        return new AgentServiceException("Agent service error (" + status + ")", status);
    }

    private ApiError tryParseError(Raw raw) {
        try {
            return mapper.readValue(raw.body(), ApiError.class);
        } catch (IOException e) {
            return null;
        }
    }
}
