package com.travelagent.web.security;

import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assumptions.assumeTrue;

import com.travelagent.web.config.AppProperties;
import com.travelagent.web.security.LinkPolicy.Trust;
import java.io.IOException;
import java.io.Reader;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.springframework.boot.context.properties.bind.Binder;
import org.springframework.boot.env.YamlPropertySourceLoader;
import org.springframework.core.env.StandardEnvironment;
import org.springframework.core.io.ClassPathResource;
import org.yaml.snakeyaml.Yaml;

/**
 * Parity between the agent's official-domain list (which decides what the agent fetches and labels) and the web's
 * {@link LinkPolicy} (which decides the "Official" badge). A host the agent treats as government must not render as an
 * unlabelled link in the browser (A10.9b, R8). Uses the real {@code application.yml} of the web app.
 */
class OfficialDomainsParityTest {

    @SuppressWarnings("unchecked")
    @Test
    void everyAgentGovernmentHostIsGovernmentInTheWebPolicy() throws IOException {
        Path file = Path.of("..", "agent", "app", "data", "official_domains.yaml");
        assumeTrue(Files.isRegularFile(file), "agent data not available");
        Map<String, Object> doc;
        try (Reader r = Files.newBufferedReader(file)) {
            doc = new Yaml().load(r);
        }
        List<String> hosts = new ArrayList<>((List<String>) doc.getOrDefault("government_global", List.of()));
        Map<String, List<String>> byCountry = (Map<String, List<String>>) doc.getOrDefault("by_country", Map.of());
        byCountry.values().forEach(hosts::addAll);

        // the web app's configured hosts, read from the shipped application.yml
        var loader = new YamlPropertySourceLoader();
        var sources = loader.load("application", new ClassPathResource("application.yml"));
        var env = new StandardEnvironment();
        sources.forEach(env.getPropertySources()::addLast);
        List<String> configured = Binder.get(env).bind("app.links.government", org.springframework.boot.context.properties.bind.Bindable.listOf(String.class)).orElse(List.of());
        LinkPolicy policy = new LinkPolicy(new AppProperties.Links(configured, List.of(), List.of()));

        List<String> failing = new ArrayList<>();
        for (String h : hosts) {
            if (policy.classify(h) != Trust.GOVERNMENT) {
                failing.add(h);
            }
        }
        assertTrue(failing.isEmpty(), "hosts the agent treats as government but the web policy does not: " + failing);
    }
}
