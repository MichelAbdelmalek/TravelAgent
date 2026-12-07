package com.travelagent.web.contract;

import java.util.List;

/** Contract 1.13: what the pasted text says, for one response. {@code sourceHost} is a host name shown as text. */
public record PasteVisaResult(
        String status,
        String reason,
        String channel,
        List<String> providers,
        String quote,
        String sourceHost,
        boolean residenceMatched,
        String comparison) {

    public PasteVisaResult {
        providers = providers == null ? List.of() : providers;
    }

    public boolean ok() {
        return "OK".equals(status);
    }
}
