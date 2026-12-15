package com.travelagent.web.contract;

/** Contract 1.18: a hosted checkout link for one fare pick. {@code expiresAt} is an ISO-8601 instant or null. */
public record FareBookLink(String url, String expiresAt) {}
