# Single image for both processes (ADR 0007): the platform runs as web
# (gunicorn) or worker (run_worker) with different commands, same code.
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_SYSTEM_PYTHON=0

# uv for reproducible installs from uv.lock (same tooling as local/CI).
COPY --from=ghcr.io/astral-sh/uv:0.9-alpine /usr/local/bin/uv /usr/local/bin/uv

WORKDIR /app

# Dependencies first: layer caching makes rebuilds cheap when only code changes.
COPY pyproject.toml uv.lock ./
RUN uv sync --no-dev --no-install-project

COPY . .
RUN uv sync --no-dev && \
    uv run --no-sync python manage.py collectstatic --noinput --settings=config.settings.production

# Non-root: the platform has no reason to run as root inside the container.
RUN useradd --create-home --shell /bin/bash appuser && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

# Web process. The worker is started with:
#   docker compose run worker  (see docker-compose.deploy.yml)
CMD ["uv", "run", "--no-sync", "gunicorn", "config.wsgi:application", \
     "--bind", "0.0.0.0:8000", "--workers", "2", "--threads", "4", \
     "--timeout", "60", "--access-logfile", "-", "--error-logfile", "-"]
