package com.travelagent.web.contract;

import java.util.List;

/** Contract 1.14: what the pasted text gave for one nationality. {@code sourceHost} is a host name shown as text. */
public record PasteEntryResult(
        String status,
        String reason,
        List<String> missing,
        String entry,
        Integer maxStayDays,
        String quote,
        String sourceHost,
        String comparison) {

    public PasteEntryResult {
        missing = missing == null ? List.of() : missing;
    }

    public boolean applied() {
        return "APPLIED".equals(status);
    }

    public boolean needsMore() {
        return "NEEDS_MORE".equals(status);
    }
}
