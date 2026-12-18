#!/bin/sh
set -eu
# Log files of the stand's services (SERVICE_LOG_DIR in dev/config/services.yaml)
SERVICE_LOG_DIR=/data/pod/service-logs
mkdir -p "$SERVICE_LOG_DIR"
touch "$SERVICE_LOG_DIR/managed-app.log" \
    "$SERVICE_LOG_DIR/cron.log" \
    "$SERVICE_LOG_DIR/failing-update.log"
echo 'Linux dev pod started' >> "$SERVICE_LOG_DIR/managed-app.log"
exec python pod.py
