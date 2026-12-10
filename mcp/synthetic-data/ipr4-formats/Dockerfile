FROM python:3.11-slim

WORKDIR /app

COPY generate.py serve.py scada_mock.py ./

RUN python /app/generate.py --out /data

ENV DATA_DIR=/data
ENV DATA_PORT=8090
EXPOSE 8090

CMD ["python", "/app/serve.py"]
