# syntax=docker/dockerfile:1
# Everything builds inside Docker: no JDK or Maven is needed on the host.
# Pin the base images by digest for reproducible builds, e.g.
#   docker build --build-arg MAVEN_IMAGE=maven:3.9.11-eclipse-temurin-21@sha256:<digest> ...
ARG MAVEN_IMAGE=maven:3.9.11-eclipse-temurin-21
ARG JRE_IMAGE=eclipse-temurin:21.0.13_9-jre

# ---------- dependencies (cached layer) ----------
FROM ${MAVEN_IMAGE} AS deps
WORKDIR /build
COPY pom.xml ./
RUN --mount=type=cache,target=/root/.m2 mvn -B -q dependency:go-offline

# ---------- test stage:  docker build --target test ./web  (or: make test-java) ----------
FROM deps AS test
COPY src src
RUN --mount=type=cache,target=/root/.m2 mvn -B test

# ---------- build stage ----------
FROM deps AS build
COPY src src
RUN --mount=type=cache,target=/root/.m2 mvn -B -q -Dmaven.test.skip=true package \
 && cp target/app.jar /build/app.jar

# ---------- runtime stage ----------
FROM ${JRE_IMAGE} AS runtime
RUN groupadd --system --gid 10001 app \
 && useradd --system --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin app
WORKDIR /app
COPY --from=build --chown=10001:10001 /build/app.jar /app/app.jar
USER 10001:10001
EXPOSE 8080
# Plain-bash health probe (no curl dependency). The container FS is read-only in compose; /tmp is a tmpfs.
HEALTHCHECK --interval=15s --timeout=5s --start-period=40s --retries=5 \
  CMD bash -c 'exec 3<>/dev/tcp/127.0.0.1/8080 && printf "GET /actuator/health HTTP/1.0\r\nHost: localhost\r\n\r\n" >&3 && grep -q "\"status\":\"UP\"" <&3' || exit 1
ENTRYPOINT ["java","-XX:MaxRAMPercentage=75","-Djava.security.egd=file:/dev/urandom","-Djava.io.tmpdir=/tmp","-jar","/app/app.jar"]
