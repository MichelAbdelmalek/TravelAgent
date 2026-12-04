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
        ApiError.Body error,
        Question question) {

    /** Pre-1.10 shape (no question). */
    public PlanStatus(String jobId, String status, Integer progressPct, String createdAt, String updatedAt,
                      String expiresAt, boolean resultAvailable, List<AgentProgress> agents, ApiError.Body error) {
        this(jobId, status, progressPct, createdAt, updatedAt, expiresAt, resultAvailable, agents, error, null);
    }

    /** Contract 1.10: the one question of an AWAITING_INPUT job. Never forwarded to the browser as is. */
    public record Question(String questionId, String code, String travelerRef, List<Choice> choices,
                           String defaultChoice, String expiresAt) {
    }

    public record Choice(String id, String country) {
    }

    public record AgentProgress(
            String name,
            String status,
            String message,
            String startedAt,
            String finishedAt,
            String errorCode) {
    }

    public boolean awaitingInput() {
        return "AWAITING_INPUT".equals(status);
    }

    public boolean finishedOk() {
        return "SUCCEEDED".equals(status) || "PARTIAL".equals(status);
    }

    public boolean finishedBad() {
        return "FAILED".equals(status) || "CANCELLED".equals(status);
    }
}
