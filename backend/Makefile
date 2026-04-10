.PHONY: install api worker-scrape worker-agent workers migrate migration-generate lint typecheck test \
       docker-up docker-down docker-build deploy-hetzner update-ip-hetzner terraform-plan terraform-apply \
       connect-staging-db connect-prod-db stop-workers-hetzner start-workers-hetzner watch-logs-hetzner \
       run-scrape-staging run-search-staging test test-api test-browser

install:
	poetry install --no-root

api:
	uvicorn app.server:app --host 0.0.0.0 --port 8000 --reload

worker-scrape:
	celery -A app.pipeline.worker:scraper_app worker \
		--pool=prefork --concurrency=2 \
		-Q scrape -n scrape@%h \
		--loglevel=info

worker-agent:
	celery -A app.pipeline.worker:agents_app worker \
		--pool=threads --concurrency=50 \
		-Q agent,admin -n agent@%h \
		--loglevel=info -B

workers:
	make worker-scrape & make worker-agent

migrate:
	alembic upgrade head

migration-generate:
	alembic revision --autogenerate -m "$(m)"

lint:
	ruff check . --fix
	ruff format .

typecheck:
	poetry run mypy app/

test:
	poetry run pytest tests/ -v -s $(ARGS)

test-search:
	RUN_SEARCH_E2E=1 poetry run pytest tests/test_search_e2e.py -v -s $(ARGS)

test-scrape:
	RUN_SCRAPE_E2E=1 poetry run pytest tests/test_scrape_api.py -v -s $(ARGS)

test-api:
	poetry run pytest tests/ -v --ignore=tests/test_browser.py --ignore=tests/test_captcha_e2e.py

test-browser:
	poetry run pytest tests/test_browser.py tests/test_captcha_e2e.py -v

format:
	poetry run ruff format app alembic
	poetry run ruff check --fix --unsafe-fixes app alembic

docker-up:
	docker compose up -d

docker-down:
	docker compose down

docker-build:
	docker compose build
	docker compose up -d

DEPLOY_ENV ?= staging
TF_DIR = deployment/environments/hetzner
NAMESPACE_PROD = scrapeme
NAMESPACE_STAGING = scrapeme-staging

deploy-hetzner:
	@echo "Deploying to Hetzner ($(DEPLOY_ENV))..."
	GHCR_USER=barbatus ./scripts/deploy-hetzner.sh $(DEPLOY_ENV)

update-ip-hetzner:
	cd $(TF_DIR) && ./update-ip.sh

terraform-plan:
	cd $(TF_DIR) && terraform init -upgrade && terraform plan

terraform-apply:
	cd $(TF_DIR) && terraform init -upgrade && terraform apply -auto-approve

stop-workers-hetzner:
	@NS=$$([ "$(DEPLOY_ENV)" = "production" ] && echo "$(NAMESPACE_PROD)" || echo "$(NAMESPACE_STAGING)"); \
	kubectl -n $$NS annotate scaledobject --all autoscaling.keda.sh/paused-replicas="0" --overwrite

start-workers-hetzner:
	@NS=$$([ "$(DEPLOY_ENV)" = "production" ] && echo "$(NAMESPACE_PROD)" || echo "$(NAMESPACE_STAGING)"); \
	kubectl -n $$NS annotate scaledobject --all autoscaling.keda.sh/paused-replicas- --overwrite

connect-staging-db:
	kubectl -n $(NAMESPACE_STAGING) port-forward svc/postgres 5433:5432

connect-prod-db:
	kubectl -n $(NAMESPACE_PROD) port-forward svc/postgres 5434:5432

watch-logs-hetzner:
	@NS=$$([ "$(DEPLOY_ENV)" = "production" ] && echo "$(NAMESPACE_PROD)" || echo "$(NAMESPACE_STAGING)"); \
	kubectl -n $$NS logs -f -l app=scrapeme --all-containers=true --max-log-requests=10

kill-tasks-hetzner:
	@NS=$$([ "$(DEPLOY_ENV)" = "production" ] && echo "$(NAMESPACE_PROD)" || echo "$(NAMESPACE_STAGING)"); \
	kubectl -n $$NS exec deploy/scrapeme-agents -- celery -A app.pipeline.worker:agents_app purge -f

run-scrape-staging:
	@curl -s --max-time 120 -X POST "http://scrapeme-staging-api.46.225.45.157.sslip.io/api/v2/scrape" \
		-H "Content-Type: application/json" \
		-d '{"urls": ["https://books.toscrape.com/"], "models": ["deepseek/deepseek-chat-v3-0324"], "prompt": "Extract all book titles from the page", "schema": {"type": "object", "properties": {"books": {"type": "array", "items": {"type": "string"}, "description": "List of book titles"}}, "required": ["books"]}}' | python -m json.tool

run-search-staging:
	@curl -s --max-time 600 -X POST "http://scrapeme-staging-api.46.225.45.157.sslip.io/api/v2/scrape" \
		-H "Content-Type: application/json" \
		-d '{"search": "weather in Warsaw today", "search_limit": 2, "use_cache": false, "models": ["openai/gpt-5-mini"], "prompt": "Extract weather details", "schema": {"type": "object", "properties": {"temperature": {"type": "string"}, "conditions": {"type": "string"}, "humidity": {"type": "string"}}, "required": ["temperature", "conditions"]}}' \
		| python -m json.tool

run-local-search:
	@curl -s --max-time 300 -X POST "http://localhost:8000/api/v2/scrape" \
		-H "Content-Type: application/json" \
		-d '{"search": "weather Toronto", "search_limit": 2, "use_cache": false, "models": ["openai/gpt-5-mini"], "prompt": "Extract weather details in C", "schema": {"type": "object", "properties": {"temperature": {"type": "string"}, "conditions": {"type": "string"}, "humidity": {"type": "string"}}, "required": ["temperature", "conditions"]}}' \
		| python3 -m json.tool

purge-queues-hetzner:
	@NS=$$([ "$(DEPLOY_ENV)" = "production" ] && echo "$(NAMESPACE_PROD)" || echo "$(NAMESPACE_STAGING)"); \
	kubectl -n $$NS exec deploy/scrapeme-agents -- celery -A app.pipeline.worker:agents_app purge -f && \
	kubectl -n $$NS exec deploy/scrapeme-scrape -- celery -A app.pipeline.worker:scraper_app purge -f
