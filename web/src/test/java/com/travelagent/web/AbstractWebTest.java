package com.travelagent.web;

import com.travelagent.web.client.AgentJson;
import com.travelagent.web.client.AgentServiceClient;
import com.travelagent.web.contract.Capabilities;
import com.travelagent.web.contract.PlanResult;
import com.travelagent.web.session.JobOwnershipRegistry;
import java.io.IOException;
import java.io.InputStream;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.BeforeEach;
import org.mockito.Mockito;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.mock.web.MockHttpSession;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.request.RequestPostProcessor;

/** Full-context MVC test base with the agent client mocked. */
@SpringBootTest
@AutoConfigureMockMvc
@ActiveProfiles("test")
public abstract class AbstractWebTest {

    @Autowired
    protected MockMvc mvc;
    @Autowired
    protected JobOwnershipRegistry registry;
    @MockitoBean
    protected AgentServiceClient client;

    @BeforeEach
    void stubCapabilities() {
        Mockito.when(client.capabilities()).thenReturn(Capabilities.unknown());
    }

    /** A session that owns the given job. */
    protected MockHttpSession ownerSession(UUID jobId, Map<String, String> names) {
        MockHttpSession session = new MockHttpSession();
        String token = UUID.randomUUID().toString();
        session.setAttribute(JobOwnershipRegistry.OWNER_ATTR, token);
        registry.register(token, jobId, names);
        return session;
    }

    /** A different visitor. */
    protected MockHttpSession strangerSession() {
        MockHttpSession session = new MockHttpSession();
        session.setAttribute(JobOwnershipRegistry.OWNER_ATTR, UUID.randomUUID().toString());
        return session;
    }

    protected static RequestPostProcessor remoteAddr(String ip) {
        return request -> {
            request.setRemoteAddr(ip);
            return request;
        };
    }

    protected static PlanResult fixture(String file) {
        try (InputStream in = AbstractWebTest.class.getResourceAsStream("/fixtures/" + file)) {
            return AgentJson.lenient().readValue(in, PlanResult.class);
        } catch (IOException e) {
            throw new IllegalStateException(e);
        }
    }
}
