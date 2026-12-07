#!/usr/bin/env bash
# Полный запуск: модели на GPU + веб-приложение. HOST=0.0.0.0 — открыть для других устройств.
set -e
cd "$(dirname "$0")/.."
curl -sf localhost:8081/health >/dev/null && curl -sf localhost:8082/health >/dev/null || ./scripts/start_models.sh
[ -f logs/app.pid ] && kill $(cat logs/app.pid) 2>/dev/null || true
for i in $(seq 1 20); do curl -sf localhost:${PORT:-8077}/api/info >/dev/null || break; sleep 0.5; done  # ждём, пока старый процесс освободит порт
nohup uv run uvicorn app.server:app --host ${HOST:-127.0.0.1} --port ${PORT:-8077} > logs/app.log 2>&1 &
echo $! > logs/app.pid
for i in $(seq 1 30); do curl -sf localhost:${PORT:-8077}/api/info >/dev/null && { echo "app ready: http://localhost:${PORT:-8077}"; exit 0; }; sleep 1; done
echo "app failed"; tail -20 logs/app.log; exit 1
