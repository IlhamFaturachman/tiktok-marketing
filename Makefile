PY ?= .venv/bin/python

.PHONY: install daily db-init db-load api discover profiles verify report test lint up down logs pipeline backup

install:
	$(PY) -m pip install -e ".[dev]"

daily:
	./scripts/run_daily.sh

db-init:
	./scripts/bootstrap_db.sh

db-load:
	$(PY) -m tiktok_marketing.loader \
		--input data/trending.json \
		--creators data/creators.csv \
		--posts data/creators_posts.csv \
		--diff data/history/latest_diff.json \
		--verification data/verification.json

api:
	$(PY) -m uvicorn tiktok_marketing.api:app --reload

up:
	docker compose up -d --build

down:
	docker compose down

logs:
	docker compose logs -f api

pipeline:
	docker compose --profile tools run --rm pipeline

backup:
	./scripts/backup_db.sh

discover:
	$(PY) -m tiktok_marketing.discovery --categories all --pages 4 --out data/trending.json

profiles:
	$(PY) -m tiktok_marketing.profiles --users data/creators.txt --limit 100 --out data/creators.csv

verify:
	$(PY) -m tiktok_marketing.verify --input data/trending.json --sample 10 --top 5

report:
	$(PY) -m tiktok_marketing.report \
		--input data/trending.json \
		--creators data/creators.csv \
		--diff data/history/latest_diff.json \
		--out data/reports/marketing_report.xlsx

test:
	$(PY) -m pytest

lint:
	$(PY) -m ruff check tiktok_marketing tests
