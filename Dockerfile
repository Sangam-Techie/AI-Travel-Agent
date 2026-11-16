# Dockerfile
FROM python:3.11-slim

# The virtualenv lives OUTSIDE /app on purpose: docker-compose bind-mounts the
# project folder over /app for live reload, which would hide a /app/.venv.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_LINK_MODE=copy \
    PATH="/opt/venv/bin:$PATH"

WORKDIR /app

# uv installs exactly the versions pinned in uv.lock (same as local dev and Render)
RUN pip install --no-cache-dir uv

# Layer 1: dependencies. Rebuilt only when pyproject.toml or uv.lock change.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# Layer 2: application code (.dockerignore keeps .env, .git and .venv out)
COPY . .

# Run as an unprivileged user so a bug in the app can't act as root in the container
RUN useradd --create-home --uid 1000 appuser && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')" || exit 1

CMD ["uvicorn", "src.api.server:app", "--host", "0.0.0.0", "--port", "8000"]
