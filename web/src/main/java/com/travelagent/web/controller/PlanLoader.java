package com.travelagent.web.controller;

import com.travelagent.web.client.AgentServiceClient;
import com.travelagent.web.client.AgentServiceException;
import com.travelagent.web.contract.PlanResult;
import com.travelagent.web.session.JobOwnershipRegistry;
import com.travelagent.web.session.JobOwnershipRegistry.OwnedJob;
import java.util.Optional;
import org.springframework.stereotype.Component;

/** Loads a finished plan for an owned job (short-lived cache in front of the agent service). */
@Component
public class PlanLoader {

    private final AgentServiceClient client;
    private final JobOwnershipRegistry registry;

    public PlanLoader(AgentServiceClient client, JobOwnershipRegistry registry) {
        this.client = client;
        this.registry = registry;
    }

    /**
     * @return the result, or empty if the job is not finished yet
     * @throws ResourceNotFoundException if the agent no longer knows the job (expired or deleted)
     */
    public Optional<PlanResult> load(OwnedJob job) {
        Optional<PlanResult> cached = registry.cachedResult(job.jobId());
        if (cached.isPresent()) {
            return cached;
        }
        try {
            Optional<PlanResult> fresh = client.result(job.jobId());
            fresh.ifPresent(r -> {
                if ("SUCCEEDED".equals(r.status()) || "PARTIAL".equals(r.status())) {
                    registry.cacheResult(job.jobId(), r);
                }
            });
            return fresh;
        } catch (AgentServiceException.NotFound e) {
            registry.remove(job.jobId());
            throw new ResourceNotFoundException();
        }
    }
}
