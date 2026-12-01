package com.travelagent.web.view;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import org.junit.jupiter.api.Test;

/**
 * Spring's th:field renders a hidden "_name" input right after every checkbox, so the label is NOT the checkbox's
 * adjacent sibling. Chip styles must use the general-sibling combinator or a selected chip never looks selected.
 */
class ChipSelectorTest {

    private static String appCss() throws IOException {
        try (InputStream in = ChipSelectorTest.class.getResourceAsStream("/static/css/app.css")) {
            return new String(in.readAllBytes(), StandardCharsets.UTF_8);
        }
    }

    @Test
    void chipStatesUseTheGeneralSiblingCombinator() throws IOException {
        String css = appCss();
        assertTrue(css.contains(".ta-chips .form-check-input:checked ~ .form-check-label"));
        assertTrue(css.contains(".ta-chips .form-check-input:focus-visible ~ .form-check-label"));
        assertFalse(css.contains(".ta-chips .form-check-input:checked + .form-check-label"),
                "adjacent-sibling selector never matches because of the hidden _name input");
        assertFalse(css.contains(".ta-chips .form-check-input:focus-visible + .form-check-label"));
    }
}
