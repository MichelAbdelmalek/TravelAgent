package com.travelagent.web.session;

import com.github.benmanes.caffeine.cache.Cache;
import com.github.benmanes.caffeine.cache.Caffeine;
import com.travelagent.web.config.AppProperties;
import com.travelagent.web.contract.PlanResult;
import jakarta.servlet.http.HttpSession;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Duration;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import org.springframework.stereotype.Component;

/**
 * Maps job ids to their owner. The owner is a random token stored in the HTTP session ({@code TA_OWNER}) so it
 * survives session-id rotation. A job that belongs to another owner is indistinguishable from an unknown job:
 * callers answer 404 in both cases (no IDOR, no information leak). Traveler names live only here.
 */
@Component
public class JobOwnershipRegistry {

    public static final String OWNER_ATTR = "TA_OWNER";
    private static final Duration RESULT_TTL = Duration.ofMinutes(30);

    public record OwnedJob(String ownerToken, UUID jobId, Map<String, String> refToName) {
    }

    private final Cache<UUID, OwnedJob> jobs;
    private final Cache<UUID, PlanResult> results = Caffeine.newBuilder()
            .expireAfterWrite(RESULT_TTL)
            .maximumSize(500)
            .build();

    public JobOwnershipRegistry(AppProperties props) {
        this.jobs = Caffeine.newBuilder()
                .expireAfterWrite(props.jobOwnershipTtl())
                .maximumSize(10_000)
                .build();
    }

    /** Returns the owner token of the session, creating the session and token if needed. */
    public static String ownerToken(HttpSession session) {
        Object existing = session.getAttribute(OWNER_ATTR);
        if (existing instanceof String s && !s.isBlank()) {
            return s;
        }
        String token = UUID.randomUUID().toString();
        session.setAttribute(OWNER_ATTR, token);
        return token;
    }

    /** Owner token if the session already has one (never creates a session). */
    public static Optional<String> existingOwnerToken(HttpSession sessionOrNull) {
        if (sessionOrNull == null) {
            return Optional.empty();
        }
        Object existing = sessionOrNull.getAttribute(OWNER_ATTR);
        return existing instanceof String s && !s.isBlank() ? Optional.of(s) : Optional.empty();
    }

    public void register(String ownerToken, UUID jobId, Map<String, String> refToName) {
        jobs.put(jobId, new OwnedJob(ownerToken, jobId, Map.copyOf(refToName)));
    }

    public Optional<OwnedJob> find(String ownerToken, UUID jobId) {
        if (ownerToken == null || jobId == null) {
            return Optional.empty();
        }
        OwnedJob job = jobs.getIfPresent(jobId);
        if (job == null || !constantTimeEquals(job.ownerToken(), ownerToken)) {
            return Optional.empty();
        }
        return Optional.of(job);
    }

    public Optional<OwnedJob> findFor(HttpSession sessionOrNull, UUID jobId) {
        return existingOwnerToken(sessionOrNull).flatMap(t -> find(t, jobId));
    }

    public void remove(UUID jobId) {
        jobs.invalidate(jobId);
        results.invalidate(jobId);
    }

    public Optional<PlanResult> cachedResult(UUID jobId) {
        return Optional.ofNullable(results.getIfPresent(jobId));
    }

    /** The plan changed on the agent (a pasted entry rule): the next load fetches it again. */
    public void evictResult(UUID jobId) {
        results.invalidate(jobId);
    }

    public void cacheResult(UUID jobId, PlanResult result) {
        results.put(jobId, result);
    }

    private static boolean constantTimeEquals(String a, String b) {
        return MessageDigest.isEqual(a.getBytes(StandardCharsets.UTF_8), b.getBytes(StandardCharsets.UTF_8));
    }
}
