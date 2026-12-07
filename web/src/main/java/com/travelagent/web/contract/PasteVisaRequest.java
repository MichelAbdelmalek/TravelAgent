package com.travelagent.web.contract;

/** Contract 1.13: what a person pasted from an official visa page. Never logged, never stored. */
public record PasteVisaRequest(String residence, String destination, String sourceUrl, String text) {

    /** Same cap as the agent's; the web service refuses longer text before any call. */
    public static final int MAX_TEXT = 20_000;
    public static final int MAX_URL = 500;

    @Override
    public String toString() {
        return "PasteVisaRequest[" + residence + "->" + destination + "]"; // the text and the URL stay out of any log
    }
}
