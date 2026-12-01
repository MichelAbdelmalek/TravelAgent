.DEFAULT_GOAL := help
SHELL := /bin/bash

# Everything runs inside Docker. Host requirements: Docker (with Compose v2) and make.

COMPOSE      := docker compose
COMPOSE_GPU  := docker compose -f docker-compose.yml -f docker-compose.gpu.yml
COMPOSE_HOST := docker compose -f docker-compose.yml -f docker-compose.host-llm.yml

MAVEN_IMAGE  ?= maven:3.9.11-eclipse-temurin-21
REPO         := $(CURDIR)
# Tag of the python test image; override (AGENT_TEST_IMAGE=...) so parallel checkouts do not overwrite each other's tag.
AGENT_TEST_IMAGE ?= travelagent-agent:test

.PHONY: help init check-env build up up-gpu up-hostllm pull-models logs ps down clean \
        test test-py test-java lint audit audit-py lock hmac-vectors bench-llm probe-llm bench-tasks

help: ## list targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  %-14s %s\n", $$1, $$2}'

init: ## create .env with random secrets (generated in a container)
	@bash scripts/init-env.sh

check-env: ## verify .env has the required secrets (values are never printed)
	@bash scripts/check-env.sh

build: check-env ## build all images
	$(COMPOSE) build

up: check-env ## start everything in Docker (CPU Ollama)  ->  http://127.0.0.1:8080
	$(COMPOSE) up --build -d

up-gpu: check-env ## start everything in Docker with NVIDIA GPU for Ollama
	$(COMPOSE_GPU) up --build -d

up-hostllm: check-env ## optional: use an Ollama running on the host (faster on Apple Silicon)
	$(COMPOSE_HOST) up --build -d

pull-models: ## (re)pull the configured models into the Ollama container
	$(COMPOSE) run --rm ollama-init

logs: ## follow logs
	$(COMPOSE) logs -f --tail=200

ps: ## show service status
	$(COMPOSE) ps

down: ## stop and remove containers (keeps the model volume)
	$(COMPOSE) down

clean: ## stop and remove containers AND volumes (deletes downloaded models)
	$(COMPOSE) down -v

test: test-py test-java ## run all tests in containers

test-py: ## python tests (in a container; repo mounted read-only so ../contracts is visible)
	docker build --target test -t $(AGENT_TEST_IMAGE) ./agent
	docker run --rm --network none -v "$(REPO)":/repo:ro -w /repo/agent \
	  -e PYTHONDONTWRITEBYTECODE=1 $(AGENT_TEST_IMAGE) pytest -q -p no:cacheprovider

test-java: ## java tests (in a Maven container; repo mounted so ../contracts is visible)
	docker run --rm -v "$(REPO)":/repo -w /repo/web -v travelagent_m2:/root/.m2 $(MAVEN_IMAGE) mvn -B test

lint: ## ruff + mypy (in a container)
	docker build --target test -t $(AGENT_TEST_IMAGE) ./agent
	docker run --rm --network none -v "$(REPO)":/repo:ro -w /repo/agent $(AGENT_TEST_IMAGE) \
	  sh -c "ruff check --no-cache . && mypy --cache-dir=/tmp/mypy app"

audit-py: ## pip-audit of the hash-locked agent requirements only (in a container)
	docker build --target test -t $(AGENT_TEST_IMAGE) ./agent
	docker run --rm -v "$(REPO)":/repo:ro -w /repo/agent $(AGENT_TEST_IMAGE) pip-audit -r requirements.txt

audit: ## dependency audits (in containers)
	docker build --target test -t $(AGENT_TEST_IMAGE) ./agent
	docker run --rm -v "$(REPO)":/repo:ro -w /repo/agent $(AGENT_TEST_IMAGE) pip-audit -r requirements.txt
	docker run --rm -v "$(REPO)":/repo -w /repo/web -v travelagent_m2:/root/.m2 $(MAVEN_IMAGE) mvn -B -Paudit verify

lock: ## regenerate fully pinned, hashed agent/requirements.txt (in a container)
	docker run --rm -v "$(REPO)/agent":/work -w /work python:3.12.8-slim-bookworm \
	  sh -c "pip install -q uv && uv pip compile pyproject.toml -c lock-constraints.txt --generate-hashes -o requirements.txt"

hmac-vectors: ## generate contracts/test-vectors/hmac.json shared by Java & Python tests
	docker run --rm --network none -v "$(REPO)":/repo -w /repo python:3.12.8-slim-bookworm \
	  python scripts/gen_hmac_vectors.py

BENCH_MODELS ?= qwen3:4b-instruct-2507-q4_K_M
bench-llm: ## measure prompt/eval tok/s per model in the running ollama container (BENCH_MODELS="qwen3:4b qwen3:1.7b"); short, fixed prompt
	@for m in $(BENCH_MODELS); do \
	  echo "== $$m =="; \
	  $(COMPOSE) exec -T ollama ollama pull $$m >/dev/null 2>&1 || true; \
	  python3 -c "print('Summarize in 100 words the benefits of travelling by train in Europe. ' * 140 + '/no_think')" \
	    | $(COMPOSE) exec -T ollama ollama run $$m --verbose 2>&1 >/dev/null | grep -E "eval rate|eval count|total duration"; \
	done

MODEL ?= qwen3:4b-instruct-2507-q4_K_M
PROBE_ARGS ?=
probe-llm: ## non-thinking probe P1-P3 against the internal Ollama (make probe-llm MODEL=<tag> [PROBE_ARGS=--quick]); needs the stack up
	$(COMPOSE) exec -T agent python - $(MODEL) $(PROBE_ARGS) < scripts/probe_llm.py

MODELS ?= qwen3:4b-instruct-2507-q4_K_M
TASKS ?= ITINERARY DINING HOTELS SYNTH FLIGHTS_SUMMARY
BENCH_ARGS ?=
bench-tasks: ## per-task benchmark with INSTALLED models only, never pulls (make bench-tasks MODELS="a b" TASKS="ITINERARY DINING" [BENCH_ARGS="--repeats 2 --show-samples 3"]); needs the stack's ollama up
	$(COMPOSE) run --rm --no-deps -e PYTHONPATH=/srv/agent -e BENCH_CONTRACTS=/contracts/examples \
	  -v "$(REPO)/contracts":/contracts:ro -v "$(REPO)/scripts/bench_tasks.py":/bench/bench_tasks.py:ro \
	  agent python /bench/bench_tasks.py --models $(MODELS) --tasks $(TASKS) $(BENCH_ARGS)
