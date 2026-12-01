package com.travelagent.web.client;

import java.io.IOException;
import java.net.URI;
import java.util.Map;
import org.springframework.http.HttpRequest;
import org.springframework.http.client.ClientHttpRequestExecution;
import org.springframework.http.client.ClientHttpRequestInterceptor;
import org.springframework.http.client.ClientHttpResponse;

/**
 * Signs the exact serialized body bytes and the path+query exactly as sent. Body bytes are produced by
 * AgentServiceClient before the request reaches the interceptor, so what is signed is what goes on the wire.
 */
public class HmacSigningInterceptor implements ClientHttpRequestInterceptor {

    private final HmacSigner signer;

    public HmacSigningInterceptor(HmacSigner signer) {
        this.signer = signer;
    }

    @Override
    public ClientHttpResponse intercept(HttpRequest request, byte[] body, ClientHttpRequestExecution execution)
            throws IOException {
        URI uri = request.getURI();
        String pathAndQuery = uri.getRawPath() + (uri.getRawQuery() != null ? "?" + uri.getRawQuery() : "");
        Map<String, String> headers = signer.sign(request.getMethod().name(), pathAndQuery, body);
        headers.forEach((k, v) -> request.getHeaders().set(k, v));
        return execution.execute(request, body);
    }
}
