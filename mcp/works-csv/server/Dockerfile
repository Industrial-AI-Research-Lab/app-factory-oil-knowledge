FROM python:3.11-slim

ARG MCP_VERSION=1.1.0
LABEL org.opencontainers.image.title="works-csv-mcp" \
      org.opencontainers.image.version="${MCP_VERSION}"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app/src:/app/shared_code \
    PORT=8080

WORKDIR /app

COPY works-csv/server/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY shared_code/mcp_transport ./shared_code/mcp_transport
COPY works-csv/server/src/ ./src/
COPY works-csv/VERSION ./VERSION

RUN useradd --create-home --uid 10001 appuser \
    && chown -R appuser:appuser /app
USER appuser

EXPOSE 8080

# works-csv MCP preflight -> suggested_mode: streamable-http, endpoint /mcp on 8080
CMD ["python", "-m", "works_csv_mcp", "--transport", "streamable-http"]
