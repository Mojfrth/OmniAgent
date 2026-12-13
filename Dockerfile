# Build the Codex CLI with a current Node runtime.
FROM node:24-bookworm-slim AS codex-cli
ARG CODEX_VERSION=0.177.4
RUN npm install --prefix /opt/codex "@openai/codex@${CODEX_VERSION}"

# One Python image is shared by the worker, scheduler, and channel services.
FROM python:3.12-slim

# Runtime libraries for Node/Codex, plus tools useful to the agent in its workspace.
RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates curl git tzdata libstdc++6 libatomic1 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=codex-cli /usr/local/bin/node /usr/local/bin/node
COPY --from=codex-cli /opt/codex /opt/codex
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

# Everything runs as an ordinary user, never root.
RUN useradd --create-home --uid 1000 agent \
    && mkdir -p /run/agent-secrets && chown agent /run/agent-secrets
# Owned by root, so the agent can't change how secrets get used (see the file).
COPY --chmod=755 with-secrets /usr/local/bin/with-secrets
USER agent
WORKDIR /app

# Mount points for persistent state and generated private sites.
RUN mkdir -p data/agent-home/.codex data/workspace.git agent/sites

ENV PATH=/app/.venv/bin:/home/agent/.local/bin:/opt/codex/node_modules/.bin:$PATH \
    PYTHONUNBUFFERED=1

COPY --chown=agent pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --python-preference only-system
COPY --chown=agent . .

# Compose services can override this with scheduler.py, console.py, etc.
CMD ["uv", "run", "worker.py"]
