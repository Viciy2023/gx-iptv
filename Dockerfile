FROM python:3.12-alpine

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=CST-8 \
    OUTPUT_DIR=/data \
    HOST_OUTPUT_DIR=/mnt/docker-data/gx-iptv \
    EPG_INTERVAL_HOURS=4 \
    CHANNELS_DAILY_HOUR=8 \
    APP_SCRIPTS_DIR=/app/scripts

WORKDIR /app

# 上游脚本原样打包到 /app/scripts（上游根目录 *.py）
COPY *.py /app/scripts/
# 我们自己的调度入口
COPY app_runner/runner.py /app/runner.py

VOLUME ["/data"]

CMD ["python", "/app/runner.py"]
