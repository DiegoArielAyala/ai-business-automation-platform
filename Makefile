PYTHON ?= python3
UV ?= uv
VENV := .venv
BIN := $(VENV)/bin
TAILWIND_VERSION ?= v4.3.5
TAILWIND_PLATFORM ?= linux-x64
TAILWIND ?= ./bin/tailwindcss

.PHONY: help setup db up down migrate makemigrations run worker test test-cov lint format tailwind css shell

help:
	@echo "setup          Create the virtualenv and install dependencies"
	@echo "db             Start PostgreSQL with Docker Compose"
	@echo "up / down      Start or stop local services"
	@echo "migrate        Apply database migrations"
	@echo "makemigrations Create new migrations"
	@echo "run            Run the Django development server"
	@echo "worker         Run the background step worker"
	@echo "test           Run the test suite"
	@echo "test-cov       Run tests with coverage"
	@echo "lint / format  Check or auto-fix code style"
	@echo "tailwind       Download the Tailwind standalone CLI"
	@echo "css            Build Tailwind CSS"
	@echo "shell          Open the Django shell"

setup:
	$(UV) sync --extra dev
	@test -f .env || cp .env.example .env

db:
	docker compose up -d db

up: db

down:
	docker compose down

migrate:
	$(BIN)/python manage.py migrate

makemigrations:
	$(BIN)/python manage.py makemigrations

run:
	$(BIN)/python manage.py runserver

worker:
	$(BIN)/python manage.py run_worker

test:
	$(BIN)/pytest

test-cov:
	$(BIN)/pytest --cov=apps --cov-report=term-missing

lint:
	$(BIN)/ruff check .
	$(BIN)/ruff format --check .

format:
	$(BIN)/ruff check --fix .
	$(BIN)/ruff format .

tailwind:
	@mkdir -p bin
	@test -x $(TAILWIND) || curl -fsSL -o $(TAILWIND) https://github.com/tailwindlabs/tailwindcss/releases/download/$(TAILWIND_VERSION)/tailwindcss-$(TAILWIND_PLATFORM)
	@chmod +x $(TAILWIND)

css: tailwind
	$(TAILWIND) -i assets/css/input.css -o static/css/app.css --minify

shell:
	$(BIN)/python manage.py shell
