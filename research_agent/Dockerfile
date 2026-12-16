# research-agent (A2A, a2a-sdk). Build context = gốc repo (cần shared/).
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY shared/requirements.txt shared/requirements.txt
COPY research_agent/requirements.txt research_agent/requirements.txt
RUN pip install -r shared/requirements.txt -r research_agent/requirements.txt
COPY shared/ shared/
COPY research_agent/ research_agent/
RUN useradd --system --uid 10001 --no-create-home a2a
USER a2a
EXPOSE 8000
CMD ["python", "-m", "research_agent.server"]
