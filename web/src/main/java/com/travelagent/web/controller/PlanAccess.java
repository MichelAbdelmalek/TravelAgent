package com.travelagent.web.controller;

import com.travelagent.web.session.JobOwnershipRegistry;
import com.travelagent.web.session.JobOwnershipRegistry.OwnedJob;
import jakarta.servlet.http.HttpSession;
import java.util.UUID;
import org.springframework.stereotype.Component;

/** Parses job ids and enforces ownership for every /plans/** route. */
@Component
public class PlanAccess {

    private final JobOwnershipRegistry registry;

    public PlanAccess(JobOwnershipRegistry registry) {
        this.registry = registry;
    }

    /** Parses a UUID or throws {@link ResourceNotFoundException}. */
    public static UUID parse(String id) {
        if (id == null || id.length() != 36) {
            throw new ResourceNotFoundException();
        }
        try {
            return UUID.fromString(id);
        } catch (IllegalArgumentException e) {
            throw new ResourceNotFoundException();
        }
    }

    /** The job if (and only if) it belongs to this session; otherwise 404. */
    public OwnedJob require(String id, HttpSession sessionOrNull) {
        UUID jobId = parse(id);
        return registry.findFor(sessionOrNull, jobId).orElseThrow(ResourceNotFoundException::new);
    }
}
