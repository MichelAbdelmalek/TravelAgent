package com.travelagent.web.client;

import com.travelagent.web.contract.ApiError;
import java.util.List;

/** Errors from the agent service. Messages never contain request/response bodies. */
public class AgentServiceException extends RuntimeException {

    private final int httpStatus;

    public AgentServiceException(String message, int httpStatus) {
        super(message);
        this.httpStatus = httpStatus;
    }

    public AgentServiceException(String message, Throwable cause) {
        super(message, cause);
        this.httpStatus = -1;
    }

    public int httpStatus() {
        return httpStatus;
    }

    /** 404: unknown or expired job. */
    public static class NotFound extends AgentServiceException {
        public NotFound() {
            super("Agent resource not found", 404);
        }
    }

    /** 429 / 503 / connection problems: try again later. */
    public static class Unavailable extends AgentServiceException {
        public Unavailable(String message, int httpStatus) {
            super(message, httpStatus);
        }

        public Unavailable(String message, Throwable cause) {
            super(message, cause);
        }
    }

    /** 400: the agent rejected the request. Only server-chosen field names/issues are carried. */
    public static class Validation extends AgentServiceException {
        private final List<ApiError.Detail> details;

        public Validation(List<ApiError.Detail> details) {
            super("Agent rejected the request", 400);
            this.details = details == null ? List.of() : List.copyOf(details);
        }

        public List<ApiError.Detail> details() {
            return details;
        }
    }

    /** 409: no question is waiting (not awaiting, other question id, already answered or expired). */
    public static class Conflict extends AgentServiceException {
        public Conflict() {
            super("No question is waiting", 409);
        }
    }

    /** 429 from a rate-limited agent route (fare links): the caller shows a "too many requests" page. */
    public static class RateLimited extends AgentServiceException {
        public RateLimited() {
            super("Agent rate limit reached", 429);
        }
    }
}
