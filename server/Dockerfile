FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY server/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt \
    && groupadd -g 10001 airwave \
    && useradd -u 10001 -g 10001 -M -s /usr/sbin/nologin airwave

COPY shared/ /app/shared/
COPY server/airwave_server/ /app/server/airwave_server/
COPY server/web/ /app/server/web/

RUN mkdir -p /data && chown -R 10001:10001 /app /data
USER 10001:10001

ENV PYTHONPATH=/app/server
ENV AIRWAVE_DATA_DIR=/data
ENV AIRWAVE_PRESETS_PATH=/app/shared/presets/uk_eu_nafrica.json

VOLUME ["/data"]
EXPOSE 8765

CMD ["uvicorn", "airwave_server.main:app", "--host", "0.0.0.0", "--port", "8765"]
