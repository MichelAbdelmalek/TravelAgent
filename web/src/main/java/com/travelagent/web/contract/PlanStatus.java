package com.travelagent.web.contract;

import java.util.List;

public record PlanStatus(
        String jobId,
        String status,
        Integer progressPct,
        String createdAt,
        String updatedAt,
        String expiresAt,
        boolean resultAvailable,
        List<AgentProgress> agents,
        ApiError.Body error) {

    public record AgentProgress(
            String name,
            String status,
            String message,
            String startedAt,
            String finishedAt,
            String errorCode) {
    }

    public boolean finishedOk() {
        return "SUCCEEDED".equals(status) || "PARTIAL".equals(status);
    }

    public boolean finishedBad() {
        return "FAILED".equals(status) || "CANCELLED".equals(status);
    }
}
