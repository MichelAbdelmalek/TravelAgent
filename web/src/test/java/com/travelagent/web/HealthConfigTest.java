package com.travelagent.web;

import static org.junit.jupiter.api.Assertions.assertEquals;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.core.env.Environment;

/** The container's root file system is read-only (0 bytes free), so Spring's disk-space check would mark it DOWN. */
class HealthConfigTest extends AbstractWebTest {

    @Autowired
    private Environment env;

    @Test
    void diskSpaceCheckIsOffBecauseTheRootFileSystemIsReadOnly() {
        assertEquals(Boolean.FALSE, env.getProperty("management.health.diskspace.enabled", Boolean.class));
    }
}
