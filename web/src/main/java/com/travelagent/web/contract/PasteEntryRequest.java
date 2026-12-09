package com.travelagent.web.contract;

/** Contract 1.14: official page text a person pasted for the entry rule of one nationality. Never logged, never stored. */
public record PasteEntryRequest(String nationality, String sourceUrl, String text) {

    @Override
    public String toString() {
        return "PasteEntryRequest[redacted]"; // the nationality, the text and the URL stay out of any log
    }
}
