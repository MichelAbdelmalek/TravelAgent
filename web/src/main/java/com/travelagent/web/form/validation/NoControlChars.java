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

/** Rejects Unicode control characters (newline, carriage return and tab are allowed). */
@Documented
@Constraint(validatedBy = NoControlChars.Validator.class)
@Target({ElementType.FIELD, ElementType.PARAMETER, ElementType.TYPE_USE})
@Retention(RetentionPolicy.RUNTIME)
public @interface NoControlChars {

    String message() default "Contains characters that are not allowed";

    Class<?>[] groups() default {};

    Class<? extends Payload>[] payload() default {};

    class Validator implements ConstraintValidator<NoControlChars, CharSequence> {
        @Override
        public boolean isValid(CharSequence value, ConstraintValidatorContext context) {
            if (value == null) {
                return true;
            }
            for (int i = 0; i < value.length(); i++) {
                char c = value.charAt(i);
                if (c == '\n' || c == '\r' || c == '\t') {
                    continue;
                }
                if (Character.isISOControl(c) || Character.getType(c) == Character.FORMAT
                        && (c == '‮' || c == '‭' || c == '⁦' || c == '⁧')) {
                    return false;
                }
            }
            return true;
        }
    }
}
