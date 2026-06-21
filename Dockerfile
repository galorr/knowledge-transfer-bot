FROM python:3.12-slim-bookworm AS base

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app

COPY pyproject.toml uv.lock ./
COPY services/knowledge-transfer-mcp/pyproject.toml services/knowledge-transfer-mcp/pyproject.toml
COPY services/vector-agent/pyproject.toml services/vector-agent/pyproject.toml
RUN uv sync --frozen --no-dev


FROM base AS knowledge-transfer-mcp
COPY services/knowledge-transfer-mcp/app/ app/
COPY services/knowledge-transfer-mcp/server.py .
CMD ["uv", "run", "python", "server.py"]


FROM base AS vector-agent
COPY services/vector-agent/app/ app/
COPY services/vector-agent/main.py .
COPY skills/knowledge-transfer/SKILL.md /app/skill.md
ENV SKILL_MD_PATH=/app/skill.md
CMD ["uv", "run", "python", "main.py"]
