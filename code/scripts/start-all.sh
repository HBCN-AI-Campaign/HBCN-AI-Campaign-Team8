#!/usr/bin/env bash
# 一键启动本地三个服务：assistant-runtime(8090) -> backend(8000) -> frontend(5173)
# 日志写入 code/data/logs/，PID 写入 code/data/
set -e

CODE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
LOG_DIR="$CODE_DIR/data/logs"
mkdir -p "$LOG_DIR"

echo "==> 启动 assistant-runtime (8090) ..."
(cd "$CODE_DIR/assistant-runtime" && npx bun run src/index.ts > "$LOG_DIR/runtime.log" 2>&1 &)
echo $! > "$CODE_DIR/data/runtime.pid"

echo "==> 启动 backend (8000) ..."
(cd "$CODE_DIR/backend" && .venv/Scripts/python.exe -m uvicorn app.main:app --app-dir "$CODE_DIR/backend" --port 8000 > "$LOG_DIR/backend.log" 2>&1 &)
echo $! > "$CODE_DIR/data/backend.pid"

echo "==> 启动 frontend (5173) ..."
(cd "$CODE_DIR/frontend" && npm run dev > "$LOG_DIR/frontend.log" 2>&1 &)
echo $! > "$CODE_DIR/data/frontend.pid"

echo ""
echo "三个服务已在后台启动，日志："
echo "  runtime  -> $LOG_DIR/runtime.log"
echo "  backend  -> $LOG_DIR/backend.log"
echo "  frontend -> $LOG_DIR/frontend.log"
echo ""
echo "访问 http://localhost:5173（账号 operator/operator123 或 reviewer/reviewer123）"
