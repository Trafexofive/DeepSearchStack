# DeepSearchStack. `make up` starts it, `make client` builds the terminal client.
.DEFAULT_GOAL := help
.PHONY: help up down logs health client demo demo-down smoke test bench checks import

SMOKE := docker compose -p dss-smoke -f compose.yml -f tests/smoke.yml $(SMOKE_EXTRA)

help: ## this list
	@grep -hE '^[a-z-]+:.*##' $(MAKEFILE_LIST) | sed -E 's/:.*## /\t/' | expand -t 12

up: ## build and start the stack on 127.0.0.1:8083
	docker compose up -d --build --wait
	@echo "Ready. Next: make client && bin/dss"

down: ## stop it, the library stays
	docker compose down

logs: ## follow the logs, or those of one part: make logs S=crawler
	docker compose logs -f --tail 100 $(S)

health: ## is every part working
	@bin/dss health

client: ## build bin/dss in a container
	@$(MAKE) --no-print-directory -C client fetch
	docker build -q -o bin client > /dev/null && echo "bin/dss is ready"

demo: ## start a second stack with a pretend internet and model, no key needed
	PACE=0.02 DSS_PORT=18083 $(SMOKE) up -d --build --wait
	@echo "Try: DSS_URL=http://127.0.0.1:18083 bin/dss   then: make demo-down"

demo-down: ## remove the demo
	DSS_PORT=18083 $(SMOKE) down -v

smoke: ## boot all four containers, ask a question, check the answer, remove them
	@DSS_PORT=18084 $(SMOKE) up -d --build --wait \
	&& { test -n "$(SMOKE_BARE)" || $(SMOKE) exec -T app python -m dss.models; } \
	&& $(SMOKE) exec -T -e SMOKE_BARE world python /w/smoke.py \
	&& docker stats --no-stream --format "{{.Name}} {{.MemUsage}}"; r=$$?; \
	test $$r = 0 || $(SMOKE) logs --no-log-prefix --tail 60 app crawler gateway; \
	DSS_PORT=18084 $(SMOKE) down -v > /dev/null 2>&1; exit $$r

test: ## the fast tests, without containers
	@test -d .venv || (python3 -m venv .venv && .venv/bin/pip install -q -r requirements-dev.txt)
	.venv/bin/ruff check . && .venv/bin/python -m pytest -n 4 tests

bench: ## 40 questions with known answers against the running stack
	python3 bench/run.py $(ARGS)

checks: ## how often is the sentence check right, on 113 labelled sentences
	@docker compose build -q app
	@docker compose run --rm --no-deps -T app python -c "$$(cat bench/checks.py)" $(ARGS) < bench/checks.jsonl

import: ## bring a version 1 library over: make import FROM=volume-or-folder
	docker compose run --rm --no-deps -v $(FROM):/old:ro app python -m dss.bring /old/warehouse.db
