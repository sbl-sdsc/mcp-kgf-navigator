# The explorer as a hosted MCP server (streamable HTTP, at /mcp; health check at /health).
#   docker build -t mcp-kgf-navigator . && docker run -p 8000:8000 mcp-kgf-navigator
FROM python:3.12-slim

RUN pip install --no-cache-dir uv \
 && useradd --create-home --uid 1000 --shell /bin/bash mcp

WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src/ ./src/
ENV UV_PROJECT_ENVIRONMENT=/usr/local
RUN uv sync --frozen --no-dev --no-editable --no-cache

USER 1000
WORKDIR /home/mcp
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"]

# 0.0.0.0 also turns off the SDK's localhost-only Host check, which answers 421 behind a proxy.
CMD ["mcp-kgf-navigator", "--transport", "http", "--host", "0.0.0.0", "--port", "8000"]
