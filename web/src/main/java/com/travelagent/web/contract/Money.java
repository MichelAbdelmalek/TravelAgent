package com.travelagent.web.contract;

import java.math.BigDecimal;

/** Wire type {@code {"amount": 1234.50, "currency": "EUR"}}. */
public record Money(BigDecimal amount, String currency) {
}
