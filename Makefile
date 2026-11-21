.PHONY: help install test lint format clean run stop dev build

PYTHON ?= python3
NPM    ?= npm

help:           ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-15s\033[0m %s\n", $$1, $$2}'

install:        ## Install all deps (Python + frontend)
	$(PYTHON) -m pip install --user -r requirements.txt
	$(PYTHON) -m pip install --user -r web/backend/requirements.txt
	$(PYTHON) -m pip install --user -r agents/requirements.txt
	cd web/frontend && $(NPM) install --no-audit --no-fund

test:           ## Run all tests
	$(PYTHON) -m pytest tests/ -v

lint:           ## Run ruff linter
	$(PYTHON) -m ruff check web/backend agents douyin_download.py tests

format:         ## Auto-format code
	$(PYTHON) -m ruff format web/backend agents douyin_download.py tests

clean:          ## Clean build artifacts
	find . -name __pycache__ -type d -exec rm -rf {} + 2>/dev/null || true
	find . -name "*.pyc" -delete
	rm -rf web/frontend/dist web/server.log web/server.pid

run:            ## Start service in background
	cd web && ./start.sh --bg

stop:           ## Stop background service
	cd web && ./stop.sh

dev:            ## Start dev mode (hot reload)
	cd web && ./dev.sh

build:          ## Build frontend for production
	cd web/frontend && $(NPM) run build

docker-build:   ## Build Docker image
	docker build -t textworld/douyin-collect:latest .

docker-run:     ## Run with docker-compose
	docker-compose up -d

docker-stop:    ## Stop docker-compose
	docker-compose down