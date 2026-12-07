#!/usr/bin/env bash
# Запуск языковой модели и модели эмбеддингов на видеокарте (llama.cpp, бэкенд Vulkan).
set -e
cd "$(dirname "$0")/.."
BIN=~/projects/llama.cpp/build/bin/llama-server
LLM=${LLM_MODEL:-models/Qwen3-8B-Q4_K_M.gguf}
mkdir -p logs
for f in logs/emb.pid logs/llm.pid; do [ -f $f ] && kill $(cat $f) 2>/dev/null || true; done
sleep 1
nohup $BIN -m models/bge-m3-q8_0.gguf --embedding --port 8082 --host 127.0.0.1 \
  --device Vulkan0 -ngl 99 -c 8192 -b 8192 -ub 8192 > logs/emb.log 2>&1 &
echo $! > logs/emb.pid
nohup $BIN -m "$LLM" --alias qwen3-8b --port 8081 --host 127.0.0.1 --jinja \
  --device Vulkan0 -ngl 99 -c 12288 -fa on --cache-type-k q8_0 --cache-type-v q8_0 \
  --temp 0.3 --top-p 0.9 > logs/llm.log 2>&1 &
echo $! > logs/llm.pid
for p in 8082 8081; do
  for i in $(seq 1 90); do curl -sf localhost:$p/health >/dev/null && { echo "port $p ready"; break; }; sleep 1; done
done
