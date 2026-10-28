#!/usr/bin/env bash
# 本地一键启动/停止：assistant-runtime(8090) → rag-service(8011) → backend(8000) → frontend(5173)
# 用法：
#   scripts/local-dev.sh start    # 按依赖顺序启动全部服务（已在跑的自动跳过）
#   scripts/local-dev.sh stop     # 只停止本脚本启动的进程（按 .local-run/*.pid）
#   scripts/local-dev.sh restart  # stop + start
#   scripts/local-dev.sh status   # 查看四个服务的端口与健康状态
#   scripts/local-dev.sh logs <runtime|rag|backend|frontend>   # 跟踪日志
# 前置条件与 .env 配置见 docs/本地部署指南.md。密钥只在各服务 .env（已 gitignore），本脚本不含任何凭证。
set -u

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
RUN_DIR="$ROOT/.local-run"
LOG_DIR="$RUN_DIR/logs"
mkdir -p "$LOG_DIR"

RUNTIME_DIR="$ROOT/code/assistant-runtime"
RAG_DIR="$ROOT/code/rag-service"
BACKEND_DIR="$ROOT/code/backend"
FRONTEND_DIR="$ROOT/code/frontend"

BUN="$(command -v bun || true)"
[ -z "$BUN" ] && [ -x "$HOME/.bun/bin/bun" ] && BUN="$HOME/.bun/bin/bun"

GREEN='\033[32m'; YELLOW='\033[33m'; RED='\033[31m'; OFF='\033[0m'
ok()   { printf "${GREEN}[ OK ]${OFF} %s\n" "$*"; }
warn() { printf "${YELLOW}[跳过]${OFF} %s\n" "$*"; }
fail() { printf "${RED}[失败]${OFF} %s\n" "$*"; }

port_listening() { lsof -nP -iTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1; }

wait_healthy() { # $1=name $2=url $3=秒数
  local i=0
  while [ "$i" -lt "$3" ]; do
    curl -sf -m 2 "$2" >/dev/null 2>&1 && { ok "$1 已就绪（${i}s）"; return 0; }
    sleep 1; i=$((i + 1))
  done
  fail "$1 在 ${3}s 内未通过健康检查，查看日志：scripts/local-dev.sh logs $1"
  return 1
}

health_url() {
  case "$1" in
    runtime)  echo "http://127.0.0.1:8090/healthz" ;;
    rag)      echo "http://127.0.0.1:8011/health" ;;
    backend)  echo "http://127.0.0.1:8000/api/health" ;;
    frontend) echo "http://localhost:5173/" ;;
  esac
}

port_of() {
  case "$1" in
    runtime) echo 8090 ;; rag) echo 8011 ;; backend) echo 8000 ;; frontend) echo 5173 ;;
  esac
}

start_one() { # $1=name
  local name="$1" port; port="$(port_of "$name")"
  if port_listening "$port"; then
    warn "${name}：端口 ${port} 已有进程监听，不重复启动（若非本脚本启动的旧进程，请自行确认其配置）"
    return 0
  fi
  case "$name" in
    runtime)
      [ -z "$BUN" ] && { fail "未找到 bun（brew install bun 或 npm install -g bun），无法启动 runtime"; return 1; }
      [ -f "$RUNTIME_DIR/.env" ] || { fail "缺 $RUNTIME_DIR/.env（cp .env.example .env 后配置）"; return 1; }
      ( cd "$RUNTIME_DIR" && PATH="$HOME/.bun/bin:$PATH" nohup "$BUN" run src/index.ts >> "$LOG_DIR/runtime.log" 2>&1 & echo $! > "$RUN_DIR/runtime.pid" )
      ;;
    rag)
      [ -x "$RAG_DIR/.venv/bin/python" ] || { fail "缺 rag-service 虚拟环境，见 docs/本地部署指南.md 第五节"; return 1; }
      [ -f "$RAG_DIR/.env" ] || { fail "缺 $RAG_DIR/.env"; return 1; }
      ( cd "$RAG_DIR" && nohup .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8011 --workers 1 >> "$LOG_DIR/rag.log" 2>&1 & echo $! > "$RUN_DIR/rag.pid" )
      ;;
    backend)
      [ -x "$BACKEND_DIR/.venv/bin/python" ] || { fail "缺 backend 虚拟环境，见 docs/本地部署指南.md 第三节"; return 1; }
      [ -f "$BACKEND_DIR/.env" ] || { fail "缺 $BACKEND_DIR/.env"; return 1; }
      ( cd "$BACKEND_DIR" && nohup .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1 >> "$LOG_DIR/backend.log" 2>&1 & echo $! > "$RUN_DIR/backend.pid" )
      ;;
    frontend)
      [ -d "$FRONTEND_DIR/node_modules" ] || { fail "缺前端依赖，先在 code/frontend 执行 npm install"; return 1; }
      ( cd "$FRONTEND_DIR" && nohup npm run dev >> "$LOG_DIR/frontend.log" 2>&1 & echo $! > "$RUN_DIR/frontend.pid" )
      ;;
  esac
  wait_healthy "$name" "$(health_url "$name")" 45
}

stop_one() { # $1=name
  local pidfile="$RUN_DIR/$1.pid"
  if [ -f "$pidfile" ]; then
    local pid; pid="$(cat "$pidfile")"
    if kill "$pid" 2>/dev/null; then ok "$1 已停止（pid ${pid}）"; else warn "${1}：pid ${pid} 已不在运行"; fi
    rm -f "$pidfile"
  else
    warn "${1}：没有本脚本记录的 pid，不动端口上的其他进程"
  fi
}

cmd_start() {
  echo "==> 按依赖顺序启动：runtime → rag → backend → frontend"
  start_one runtime || true
  start_one rag || true
  start_one backend || true
  start_one frontend || true
  echo
  cmd_status
  echo
  echo "前端入口 http://localhost:5173（开发环境登录页可直接点击演示账号登录）；RAG 工作台 http://127.0.0.1:8011/ui/"
}

cmd_stop() {
  stop_one frontend; stop_one backend; stop_one rag; stop_one runtime
}

cmd_status() {
  local name port url
  for name in runtime rag backend frontend; do
    port="$(port_of "$name")"; url="$(health_url "$name")"
    if port_listening "$port"; then
      if curl -sf -m 2 "$url" >/dev/null 2>&1; then
        ok "$name  端口 $port  健康"
      else
        warn "$name  端口 $port  在监听但健康检查未通过"
      fi
    else
      printf "       %s  端口 %s  未运行\n" "$name" "$port"
    fi
  done
  # 就绪检查（带鉴权的深检查）
  local rt_tok rag_tok
  rt_tok="$(grep -E '^ASSISTANT_RUNTIME_TOKEN=' "$RUNTIME_DIR/.env" 2>/dev/null | cut -d= -f2)"
  rag_tok="$(grep -E '^SERVICE_TOKEN=' "$RAG_DIR/.env" 2>/dev/null | cut -d= -f2)"
  if [ -n "$rt_tok" ] && curl -sf -m 3 -H "Authorization: Bearer $rt_tok" http://127.0.0.1:8090/readyz >/dev/null 2>&1; then
    ok "runtime /readyz 就绪（模型已配置）"
  fi
  if [ -n "$rag_tok" ] && curl -sf -m 5 -H "Authorization: Bearer $rag_tok" http://127.0.0.1:8011/api/v1/ready >/dev/null 2>&1; then
    ok "rag /api/v1/ready 就绪（向量库 + runtime 可用）"
  fi
}

cmd_logs() {
  local name="${1:-}"
  case "$name" in
    runtime|rag|backend|frontend) exec tail -n 200 -f "$LOG_DIR/$name.log" ;;
    *) echo "用法：scripts/local-dev.sh logs <runtime|rag|backend|frontend>"; exit 1 ;;
  esac
}

case "${1:-}" in
  start)   cmd_start ;;
  stop)    cmd_stop ;;
  restart) cmd_stop; sleep 1; cmd_start ;;
  status)  cmd_status ;;
  logs)    cmd_logs "${2:-}" ;;
  *) sed -n '2,9p' "$0"; exit 1 ;;
esac
