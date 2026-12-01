package com.travelagent.web.config;

import com.travelagent.web.client.AgentJson;
import com.travelagent.web.client.AgentServiceClient;
import com.travelagent.web.client.HmacSigner;
import com.travelagent.web.client.HmacSigningInterceptor;
import java.net.http.HttpClient;
import java.time.Clock;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.client.JdkClientHttpRequestFactory;
import org.springframework.web.client.RestClient;

@Configuration
public class AgentClientConfig {

    @Bean
    public Clock clock() {
        return Clock.systemUTC();
    }

    @Bean
    public HmacSigner hmacSigner(AppProperties props, Clock clock) {
        return new HmacSigner(props.agent().hmacKeyId(), props.agent().hmacSecret(), clock);
    }

    @Bean
    public RestClient agentRestClient(AppProperties props, HmacSigner signer) {
        HttpClient http = HttpClient.newBuilder()
                .version(HttpClient.Version.HTTP_1_1)
                .followRedirects(HttpClient.Redirect.NEVER)
                .connectTimeout(props.agent().connectTimeout())
                .build();
        JdkClientHttpRequestFactory factory = new JdkClientHttpRequestFactory(http);
        factory.setReadTimeout(props.agent().readTimeout());
        return RestClient.builder()
                .baseUrl(props.agent().baseUrl())
                .requestFactory(factory)
                .requestInterceptor(new HmacSigningInterceptor(signer))
                .build();
    }

    @Bean
    public AgentServiceClient agentServiceClient(RestClient agentRestClient) {
        return new AgentServiceClient(agentRestClient, AgentJson.lenient());
    }
}
