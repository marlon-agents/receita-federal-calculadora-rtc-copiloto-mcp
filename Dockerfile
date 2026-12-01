FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    RFB_MODE=auto \
    COPILOT_HOST=0.0.0.0 \
    COPILOT_PORT=8010 \
    MCP_HOST=0.0.0.0 \
    MCP_PORT=8011

WORKDIR /app

RUN pip install --no-cache-dir uv

COPY pyproject.toml README.md LICENSE ./
COPY src ./src

RUN uv pip install --system --no-cache .

EXPOSE 8010 8011

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8010/health', timeout=3)" || exit 1

CMD ["rfb-copilot", "serve-api", "--host", "0.0.0.0", "--port", "8010"]
