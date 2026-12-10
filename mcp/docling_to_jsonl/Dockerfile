FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

COPY docling_to_jsonl/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY shared_code/ /app/shared_code/
COPY docling_to_jsonl/*.py /app/

EXPOSE 8022
CMD ["python", "server.py"]
