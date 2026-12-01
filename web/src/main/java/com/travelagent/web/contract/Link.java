package com.travelagent.web.contract;

import com.fasterxml.jackson.annotation.JsonCreator;
import com.fasterxml.jackson.annotation.JsonProperty;

/**
 * Link as produced by the agent service. {@code trust}, {@code fromTool} and {@code verified} come from
 * the server; the web app re-validates the URL and recomputes the trust class itself (see LinkPolicy).
 * A bare JSON string is tolerated and treated as a URL without metadata.
 */
public record Link(
        String url,
        String label,
        String kind,
        String domain,
        String trust,
        Boolean fromTool,
        Boolean verified) {

    /**
     * Explicit properties creator: without it, some Jackson versions ignore the implicit canonical record
     * constructor once another (delegating) creator is annotated, and every JSON-object Link fails to parse.
     */
    @JsonCreator(mode = JsonCreator.Mode.PROPERTIES)
    public Link(@JsonProperty("url") String url,
                @JsonProperty("label") String label,
                @JsonProperty("kind") String kind,
                @JsonProperty("domain") String domain,
                @JsonProperty("trust") String trust,
                @JsonProperty("from_tool") Boolean fromTool,
                @JsonProperty("verified") Boolean verified) {
        this.url = url;
        this.label = label;
        this.kind = kind;
        this.domain = domain;
        this.trust = trust;
        this.fromTool = fromTool;
        this.verified = verified;
    }

    @JsonCreator(mode = JsonCreator.Mode.DELEGATING)
    public static Link ofUrl(String url) {
        return new Link(url, null, null, null, null, null, null);
    }
}
