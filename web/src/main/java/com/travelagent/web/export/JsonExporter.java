package com.travelagent.web.export;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.SerializationFeature;
import com.travelagent.web.client.AgentJson;
import com.travelagent.web.contract.PlanResult;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.TreeMap;
import org.springframework.stereotype.Component;

/** Pretty JSON export: {@code {"travelers": {"t1": "Name"}, "plan": PlanResult}} in snake_case. */
@Component
public class JsonExporter {

    private final ObjectMapper mapper = AgentJson.lenient().enable(SerializationFeature.INDENT_OUTPUT);

    public String export(PlanResult plan, Map<String, String> names) {
        Map<String, Object> root = new LinkedHashMap<>();
        root.put("travelers", names == null ? Map.of() : new TreeMap<>(names));
        root.put("plan", plan);
        try {
            return mapper.writeValueAsString(root);
        } catch (JsonProcessingException e) {
            throw new IllegalStateException("Could not serialize plan", e);
        }
    }
}
