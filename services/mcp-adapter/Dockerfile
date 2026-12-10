# syntax=docker/dockerfile:1
# OM-06 · sl-mcp image (MCP adapter). Same shape as the KG-01 images: multi-arch, pinned tags only.
# Build from the repo root: docker build -f services/mcp-adapter/Dockerfile .
# Unprivileged (ADR-013): no factory/evaluation source, no privileged contracts, no secrets, no packages/contracts
# tree (the tool catalog is generated into src/sl_mcp/catalog.json).

FROM python:3.12.13-slim-trixie AS builder
COPY --from=ghcr.io/astral-sh/uv:0.13.6 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /src
# Workspace metadata for every member (uv needs it to read uv.lock); source only for what this image runs.
COPY pyproject.toml uv.lock .python-version ./
COPY packages/contracts/py/pyproject.toml packages/contracts/py/
COPY packages/contracts/py-privileged/pyproject.toml packages/contracts/py-privileged/
COPY packages/scenario-factory/pyproject.toml packages/scenario-factory/
COPY packages/evaluation/pyproject.toml packages/evaluation/
COPY packages/audit-verifier/pyproject.toml packages/audit-verifier/
COPY services/agent/pyproject.toml services/agent/
COPY services/supervisor/pyproject.toml services/supervisor/
COPY services/mcp-adapter/pyproject.toml services/mcp-adapter/
COPY services/mcp-adapter/src services/mcp-adapter/src
RUN uv sync --frozen --no-dev --package sl-mcp --no-editable

# Runtime: only the built venv (no uv, no workspace source or metadata).
FROM python:3.12.13-slim-trixie
RUN useradd --system --uid 10001 app
COPY --from=builder --chown=app:app /app/.venv /app/.venv
ENV PATH=/app/.venv/bin:$PATH
USER app
WORKDIR /app
EXPOSE 8000
CMD ["python", "-m", "sl_mcp.server"]
