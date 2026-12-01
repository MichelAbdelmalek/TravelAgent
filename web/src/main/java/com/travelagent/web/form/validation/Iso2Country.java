package com.travelagent.web.form.validation;

import jakarta.validation.Constraint;
import jakarta.validation.ConstraintValidator;
import jakarta.validation.ConstraintValidatorContext;
import jakarta.validation.Payload;
import java.lang.annotation.Documented;
import java.lang.annotation.ElementType;
import java.lang.annotation.Retention;
import java.lang.annotation.RetentionPolicy;
import java.lang.annotation.Target;
import java.util.Locale;
import java.util.Set;

/** ISO-3166 alpha-2 country code. Null/blank is valid (combine with @NotBlank when required). */
@Documented
@Constraint(validatedBy = Iso2Country.Validator.class)
@Target({ElementType.FIELD, ElementType.PARAMETER, ElementType.TYPE_USE})
@Retention(RetentionPolicy.RUNTIME)
public @interface Iso2Country {

    String message() default "Please choose a valid country";

    Class<?>[] groups() default {};

    Class<? extends Payload>[] payload() default {};

    class Validator implements ConstraintValidator<Iso2Country, String> {
        private static final Set<String> CODES = Set.of(Locale.getISOCountries());

        public static boolean isValidCode(String value) {
            return value != null && CODES.contains(value.trim().toUpperCase(Locale.ROOT));
        }

        @Override
        public boolean isValid(String value, ConstraintValidatorContext context) {
            return value == null || value.isBlank() || isValidCode(value);
        }
    }
}
