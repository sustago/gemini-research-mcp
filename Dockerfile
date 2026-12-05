# syntax=docker/dockerfile:1

# --- builder: resolve dependencies into /app/.venv (changes only with the lock file) ---
FROM python:3.13-slim AS builder

ENV PIP_NO_CACHE_DIR=1 \
    POETRY_NO_INTERACTION=1 \
    POETRY_VIRTUALENVS_IN_PROJECT=true
RUN pip install "poetry>=2,<3"

WORKDIR /app
COPY pyproject.toml poetry.lock poetry.toml ./
RUN poetry install --only main --no-root

# --- runtime: venv plus the server, no build tools ---
FROM python:3.13-slim

LABEL org.opencontainers.image.source="https://github.com/sustago/gemini-research-mcp" \
      org.opencontainers.image.description="MCP server for web research through Gemini, with GitHub login" \
      org.opencontainers.image.licenses="MIT"

RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin app \
    && mkdir /data && chown app:app /data

WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
COPY server.py ./

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    MCP_TRANSPORT=http \
    FASTMCP_HOME=/data

# Encrypted login store (registered clients, issued tokens): mount a volume to keep logins across restarts
VOLUME /data
EXPOSE 8000
USER app
CMD ["python", "server.py"]
