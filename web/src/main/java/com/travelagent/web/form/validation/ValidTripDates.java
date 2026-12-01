package com.travelagent.web.form.validation;

import com.travelagent.web.form.Enums.DatesMode;
import com.travelagent.web.form.TripForm;
import jakarta.validation.Constraint;
import jakarta.validation.ConstraintValidator;
import jakarta.validation.ConstraintValidatorContext;
import jakarta.validation.Payload;
import java.lang.annotation.Documented;
import java.lang.annotation.ElementType;
import java.lang.annotation.Retention;
import java.lang.annotation.RetentionPolicy;
import java.lang.annotation.Target;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.time.temporal.ChronoUnit;

/**
 * Mirrors the agent service rules (contract section 4.2).
 * EXACT: start &gt;= today, end &gt; start, at most 60 days.
 * FLEXIBLE: window_start &gt;= today, window_end &gt;= window_start, length 1..60, flex 0..7,
 * length &lt;= window length + flex.
 */
@Documented
@Constraint(validatedBy = ValidTripDates.Validator.class)
@Target({ElementType.FIELD, ElementType.TYPE})
@Retention(RetentionPolicy.RUNTIME)
public @interface ValidTripDates {

    String message() default "Invalid trip dates";

    Class<?>[] groups() default {};

    Class<? extends Payload>[] payload() default {};

    class Validator implements ConstraintValidator<ValidTripDates, TripForm.DatesForm> {

        @Override
        public boolean isValid(TripForm.DatesForm d, ConstraintValidatorContext ctx) {
            if (d == null) {
                return true; // @NotNull handles absence
            }
            LocalDate today = LocalDate.now(ZoneOffset.UTC);
            ctx.disableDefaultConstraintViolation();
            boolean ok = true;
            if (d.getMode() == DatesMode.FLEXIBLE) {
                if (d.getWindowStart() == null) {
                    ok = fail(ctx, "windowStart", "Please enter the earliest possible start date");
                } else if (d.getWindowStart().isBefore(today)) {
                    ok = fail(ctx, "windowStart", "The window cannot start in the past");
                }
                if (d.getWindowEnd() == null) {
                    ok = fail(ctx, "windowEnd", "Please enter the latest possible end date");
                } else if (d.getWindowStart() != null && d.getWindowEnd().isBefore(d.getWindowStart())) {
                    ok = fail(ctx, "windowEnd", "The window must end on or after it starts");
                }
                Integer len = d.getLengthDays();
                Integer flex = d.getFlexDays() == null ? Integer.valueOf(0) : d.getFlexDays();
                if (len == null || len < 1 || len > 60) {
                    ok = fail(ctx, "lengthDays", "Trip length must be between 1 and 60 days");
                } else if (d.getWindowStart() != null && d.getWindowEnd() != null
                        && !d.getWindowEnd().isBefore(d.getWindowStart())) {
                    long windowLen = ChronoUnit.DAYS.between(d.getWindowStart(), d.getWindowEnd()) + 1;
                    if (len > windowLen + flex) {
                        ok = fail(ctx, "lengthDays", "The trip is longer than the date window plus flexibility");
                    }
                }
                if (flex < 0 || flex > 7) {
                    ok = fail(ctx, "flexDays", "Flexibility must be between 0 and 7 days");
                }
            } else {
                if (d.getStartDate() == null) {
                    ok = fail(ctx, "startDate", "Please enter the start date");
                } else if (d.getStartDate().isBefore(today)) {
                    ok = fail(ctx, "startDate", "The start date cannot be in the past");
                }
                if (d.getEndDate() == null) {
                    ok = fail(ctx, "endDate", "Please enter the end date");
                } else if (d.getStartDate() != null) {
                    if (!d.getEndDate().isAfter(d.getStartDate())) {
                        ok = fail(ctx, "endDate", "The end date must be after the start date");
                    } else if (ChronoUnit.DAYS.between(d.getStartDate(), d.getEndDate()) > 60) {
                        ok = fail(ctx, "endDate", "Trips are limited to 60 days");
                    }
                }
            }
            return ok;
        }

        private static boolean fail(ConstraintValidatorContext ctx, String property, String message) {
            ctx.buildConstraintViolationWithTemplate(message)
                    .addPropertyNode(property)
                    .addConstraintViolation();
            return false;
        }
    }
}
