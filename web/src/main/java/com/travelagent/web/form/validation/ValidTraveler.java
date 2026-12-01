package com.travelagent.web.form.validation;

import com.travelagent.web.form.Enums.AgeGroup;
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
import java.util.List;

/**
 * Traveler cross-field rules: at least one nationality; a date of birth OR an age group; a child age for
 * child/infant without a date of birth; prior-visa rows complete and not dated in the future.
 */
@Documented
@Constraint(validatedBy = ValidTraveler.Validator.class)
@Target({ElementType.TYPE})
@Retention(RetentionPolicy.RUNTIME)
public @interface ValidTraveler {

    String message() default "Invalid traveler";

    Class<?>[] groups() default {};

    Class<? extends Payload>[] payload() default {};

    class Validator implements ConstraintValidator<ValidTraveler, TripForm.TravelerForm> {

        @Override
        public boolean isValid(TripForm.TravelerForm t, ConstraintValidatorContext ctx) {
            if (t == null) {
                return true;
            }
            ctx.disableDefaultConstraintViolation();
            boolean ok = true;

            List<String> nat = t.getNationalities();
            boolean hasNat = nat != null && nat.stream().anyMatch(n -> n != null && !n.isBlank());
            if (!hasNat) {
                ok = fail(ctx, "nationalities", "Please choose at least one nationality");
            }

            if (t.getDateOfBirth() == null && t.getAgeGroup() == null) {
                ok = fail(ctx, "ageGroup", "Please enter a date of birth or choose an age group");
            } else if (t.getDateOfBirth() == null
                    && (t.getAgeGroup() == AgeGroup.CHILD || t.getAgeGroup() == AgeGroup.INFANT)
                    && t.getChildAge() == null) {
                ok = fail(ctx, "childAge", "Please enter the child's age");
            }
            if (t.getChildAge() != null && (t.getChildAge() < 0 || t.getChildAge() > 17)) {
                ok = fail(ctx, "childAge", "Age must be between 0 and 17");
            }

            int currentYear = LocalDate.now(ZoneOffset.UTC).getYear();
            List<TripForm.PriorVisaForm> visas = t.getPriorVisas();
            if (visas != null) {
                for (int i = 0; i < visas.size(); i++) {
                    TripForm.PriorVisaForm v = visas.get(i);
                    if (v == null || v.empty()) {
                        continue;
                    }
                    if (v.getCountry() == null || v.getCountry().isBlank()) {
                        ok = failIndexed(ctx, "priorVisas", i, "country", "Please choose the country of the visa");
                    }
                    if (v.getIssuedYear() != null && (v.getIssuedYear() < 1950 || v.getIssuedYear() > currentYear)) {
                        ok = failIndexed(ctx, "priorVisas", i, "issuedYear",
                                "Year must be between 1950 and " + currentYear);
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

        private static boolean failIndexed(ConstraintValidatorContext ctx, String list, int index,
                                           String property, String message) {
            ctx.buildConstraintViolationWithTemplate(message)
                    .addPropertyNode(list)
                    .addPropertyNode(property)
                    .inIterable().atIndex(index)
                    .addConstraintViolation();
            return false;
        }
    }
}
