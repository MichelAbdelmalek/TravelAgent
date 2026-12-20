package com.travelagent.web.controller;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.travelagent.web.AbstractWebTest;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpSession;

/** With default properties the re-plan route does not exist for the user. */
class FlightReplanFlagOffTest extends AbstractWebTest {

    @Test
    void flag_off_is_404_and_agent_not_called() throws Exception {
        UUID id = UUID.randomUUID();
        MockHttpSession owner = ownerSession(id, Map.of("t1", "Jane Traveler"));
        mvc.perform(post("/plans/" + id + "/picks/fp_4/replan").session(owner).with(remoteAddr("10.91.0.1")).with(csrf()))
                .andExpect(status().isNotFound());
        verify(client, never()).replanFromPick(any(), anyString());
    }
}
