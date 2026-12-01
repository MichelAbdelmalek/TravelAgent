package com.travelagent.web.controller;

/** Unknown, expired or foreign resource. Always rendered as the same 404 (no information leak). */
public class ResourceNotFoundException extends RuntimeException {
    public ResourceNotFoundException() {
        super("Not found");
    }
}
