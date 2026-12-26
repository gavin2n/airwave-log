FROM python:3.12-slim

WORKDIR /app

COPY server/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY shared/ /app/shared/
COPY server/ /app/server/

ENV PYTHONPATH=/app/server
ENV AIRWAVE_DATA_DIR=/data
ENV AIRWAVE_PRESETS_PATH=/app/shared/presets/uk_eu_nafrica.json

VOLUME ["/data"]
EXPOSE 8765

CMD ["uvicorn", "airwave_server.main:app", "--host", "0.0.0.0", "--port", "8765"]
