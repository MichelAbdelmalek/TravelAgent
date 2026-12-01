package com.travelagent.web.view;

import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;

import com.travelagent.web.AbstractWebTest;
import org.junit.jupiter.api.Test;
import org.springframework.test.context.TestPropertySource;

/**
 * The /login page only exists when form login is enabled, so it is rendered here with the auth switch on.
 * The values are throwaway test values (the hash is a syntactically valid bcrypt string that no password matches).
 */
@TestPropertySource(properties = {
        "app.auth.enabled=true",
        "app.auth.username=ui-test",
        "app.auth.password-bcrypt=$2a$10$7EqJtq98hPqEX7fNZaFWoOa8rXyXn3Ew4nM3o5kVqz9kZ0b1c2d3e"
})
class MarkupSafetyLoginTest extends AbstractWebTest {

    @Test
    void loginPageIsCspAndArtSafe() throws Exception {
        String html = mvc.perform(get("/login").with(remoteAddr("10.91.0.2")))
                .andReturn().getResponse().getContentAsString();
        assertTrue(html.contains("<form"), "login form expected when auth is enabled");
        MarkupSafetyTest.assertSafe("login", html);
    }
}
