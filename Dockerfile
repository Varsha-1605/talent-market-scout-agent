# BUILD STAGE
FROM python:3.13-slim AS builder

COPY --from=ghcr.io/astral-sh/uv:0.11.6 /uv /uvx /bin/

WORKDIR /app

# uv Docker optimisations
ENV UV_COMPILE_BYTECODE=1
ENV UV_LINK_MODE=copy
ENV UV_PYTHON_DOWNLOADS=0

# Install dependencies first (cached if unchanged)
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-install-project --no-dev

# Copy the code and install the project (.dockerignore keeps .env, tests and data out)
COPY . ./
RUN uv sync --locked --no-dev

# PRODUCTION STAGE
FROM python:3.13-slim

WORKDIR /app

RUN useradd -m appuser && chown -R appuser:appuser /app

COPY --from=builder --chown=appuser:appuser /app /app

# The Adzuna and exchange-rate caches are written here; a new named volume copies this ownership
RUN mkdir -p /app/data && chown appuser:appuser /app/data

USER appuser

ENV PATH="/app/.venv/bin:$PATH"
ENV PYTHONUNBUFFERED=1
ENV PORT=8000

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=20s --retries=3 \
  CMD python -c "import os,urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:'+os.environ['PORT']+'/api/health').status==200 else 1)"

# exec replaces the shell so the server receives SIGTERM for a clean shutdown
CMD ["/bin/sh", "-c", "exec python run_server.py --host 0.0.0.0 --port \"$PORT\""]
