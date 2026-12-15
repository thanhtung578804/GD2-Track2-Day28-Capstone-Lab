FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 LANGSMITH_TRACING=false
WORKDIR /app
COPY shared/requirements.txt shared/requirements.txt
COPY agent_api/requirements.txt agent_api/requirements.txt
RUN pip install -r shared/requirements.txt -r agent_api/requirements.txt
COPY shared/ shared/
COPY agent_api/ agent_api/
USER 65534:65534
CMD ["python", "-m", "uvicorn", "agent_api.app:app", "--host", "0.0.0.0", "--port", "8000"]
