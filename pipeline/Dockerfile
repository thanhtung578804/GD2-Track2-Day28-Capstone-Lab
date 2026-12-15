FROM python:3.12-slim

WORKDIR /app

COPY pipeline/requirements.txt /app/pipeline/requirements.txt
RUN pip install --no-cache-dir -r /app/pipeline/requirements.txt

COPY shared/ /app/shared/
COPY contracts/ /app/contracts/
COPY docs_corpus/ /app/docs_corpus/
COPY data_gen/ /app/data_gen/
COPY pipeline/ /app/pipeline/

ENV PYTHONPATH=/app
EXPOSE 8000

CMD ["uvicorn", "pipeline.app:app", "--host", "0.0.0.0", "--port", "8000"]
