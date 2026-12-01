package com.travelagent.web.contract;

import java.util.List;

/** Error envelope: {@code {"error": {"code": "...", "message": "...", "details": [...]}}}. */
public record ApiError(Body error) {

    public record Body(String code, String message, List<Detail> details) {
    }

    public record Detail(String field, String issue) {
    }
}
