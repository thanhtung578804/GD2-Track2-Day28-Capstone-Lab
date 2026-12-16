FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY sandbox_runner/requirements.txt sandbox_runner/requirements.txt
RUN pip install -r sandbox_runner/requirements.txt
COPY shared/metrics.py shared/metrics.py
COPY sandbox_runner/app.py sandbox_runner/app.py
CMD ["python", "-m", "uvicorn", "sandbox_runner.app:app", "--host", "0.0.0.0", "--port", "8000"]
