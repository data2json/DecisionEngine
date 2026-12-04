# syntax=docker/dockerfile:1.7
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_SYSTEM_PYTHON=1

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

ARG INSTALL_EXTRAS=""

# 1. Install dependencies first (cached across src/ edits)
COPY pyproject.toml ARCHITECTURE.md alembic.ini ./
RUN --mount=type=cache,target=/root/.cache/uv \
    mkdir -p src/decision_engine && touch src/decision_engine/__init__.py && \
    uv pip install ".${INSTALL_EXTRAS}" && \
    rm -rf src

# 2. Copy application code & install package without re-resolving deps
COPY alembic ./alembic
COPY calibrations ./calibrations
COPY src ./src
RUN uv pip install --no-deps --no-cache .

EXPOSE 8000

CMD ["uvicorn", "decision_engine.api:app", "--host", "0.0.0.0", "--port", "8000"]
