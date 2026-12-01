package com.travelagent.web.controller;

import com.travelagent.web.config.AppProperties;
import com.travelagent.web.reference.ReferenceData;
import com.travelagent.web.view.Fmt;
import org.springframework.web.bind.annotation.ControllerAdvice;
import org.springframework.web.bind.annotation.ModelAttribute;

/** Model attributes available to every view. */
@ControllerAdvice
public class ModelAdvice {

    private final ReferenceData ref;
    private final Fmt fmt;
    private final boolean authEnabled;

    public ModelAdvice(ReferenceData ref, Fmt fmt, AppProperties props) {
        this.ref = ref;
        this.fmt = fmt;
        this.authEnabled = props.auth().enabled();
    }

    @ModelAttribute("ref")
    public ReferenceData ref() {
        return ref;
    }

    @ModelAttribute("fmt")
    public Fmt fmt() {
        return fmt;
    }

    @ModelAttribute("authEnabled")
    public boolean authEnabled() {
        return authEnabled;
    }
}
