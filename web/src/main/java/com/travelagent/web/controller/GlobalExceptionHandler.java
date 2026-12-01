package com.travelagent.web.controller;

import com.travelagent.web.client.AgentServiceException;
import java.util.UUID;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.HttpStatus;
import org.springframework.http.HttpStatusCode;
import org.springframework.security.access.AccessDeniedException;
import org.springframework.security.core.AuthenticationException;
import org.springframework.web.ErrorResponse;
import org.springframework.web.bind.annotation.ControllerAdvice;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.web.servlet.ModelAndView;

/**
 * Renders error.html with a generic message and a correlation id. Stack traces, exception messages and
 * request data are never shown to the user and never logged: only the exception class and the id.
 */
@ControllerAdvice
public class GlobalExceptionHandler {

    private static final Logger log = LoggerFactory.getLogger(GlobalExceptionHandler.class);

    @ExceptionHandler(ResourceNotFoundException.class)
    public ModelAndView notFound() {
        return error(HttpStatus.NOT_FOUND, "Page not found",
                "We could not find that page. If it was a plan, it may have expired or been deleted. "
                        + "Plans are only kept for a few hours.", null);
    }

    @ExceptionHandler(AgentServiceException.Unavailable.class)
    public ModelAndView unavailable(AgentServiceException.Unavailable ex) {
        String id = correlation(ex);
        return error(HttpStatus.SERVICE_UNAVAILABLE, "The planning service is busy",
                "Please try again in a few minutes.", id);
    }

    @ExceptionHandler(AgentServiceException.class)
    public ModelAndView agent(AgentServiceException ex) {
        String id = correlation(ex);
        return error(HttpStatus.BAD_GATEWAY, "Something went wrong",
                "The planning service returned an unexpected answer. Please try again.", id);
    }

    @ExceptionHandler(ResponseStatusException.class)
    public ModelAndView responseStatus(ResponseStatusException ex) {
        HttpStatusCode code = ex.getStatusCode();
        String id = correlation(ex);
        if (code.value() == HttpStatus.PAYLOAD_TOO_LARGE.value()) {
            return error(code, "This plan is too large to export",
                    "Please use the print view of the plan and save it as PDF from your browser.", id);
        }
        return error(code, "Something went wrong", "Please try again.", id);
    }

    @ExceptionHandler(Exception.class)
    public ModelAndView any(Exception ex) throws Exception {
        if (ex instanceof AccessDeniedException || ex instanceof AuthenticationException) {
            throw ex; // let Spring Security handle it
        }
        String id = correlation(ex);
        if (ex instanceof ErrorResponse er) {
            HttpStatusCode code = er.getStatusCode();
            return error(code, code.is4xxClientError() ? "That request could not be processed" : "Something went wrong",
                    "Please go back and try again.", id);
        }
        return error(HttpStatus.INTERNAL_SERVER_ERROR, "Something went wrong",
                "An unexpected error occurred. Please try again. If it keeps happening, quote the reference below.", id);
    }

    private static String correlation(Exception ex) {
        String id = UUID.randomUUID().toString();
        log.error("request failed correlation={} type={}", id, ex.getClass().getName());
        return id;
    }

    private static ModelAndView error(HttpStatusCode status, String title, String message, String correlationId) {
        ModelAndView mav = new ModelAndView("error");
        mav.setStatus(status);
        mav.addObject("status", status.value());
        mav.addObject("title", title);
        mav.addObject("message", message);
        mav.addObject("correlationId", correlationId);
        return mav;
    }
}
