# Một image cho cả 3 MCP server; compose chọn server qua `command`.
# Build context = gốc repo (cần shared/).
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY shared/requirements.txt shared/requirements.txt
COPY mcp_servers/requirements.txt mcp_servers/requirements.txt
RUN pip install -r shared/requirements.txt -r mcp_servers/requirements.txt
COPY shared/ shared/
COPY mcp_servers/ mcp_servers/
RUN useradd --system --uid 10001 --no-create-home mcp
USER mcp
EXPOSE 8000
CMD ["python", "-m", "mcp_servers.data_server"]
