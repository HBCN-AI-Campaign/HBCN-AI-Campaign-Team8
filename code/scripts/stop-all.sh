#!/usr/bin/env bash
# 停止本地三个服务（按 PID 文件清理）
CODE_DIR="$(cd "$(dirname "$0")/.." && pwd)"

stop_by_pid() {
  local name="$1"
  local pidfile="$CODE_DIR/data/$name.pid"
  if [ -f "$pidfile" ]; then
    local pid
    pid="$(cat "$pidfile")"
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
      echo "==> 停止 $name (PID $pid)"
      kill "$pid" 2>/dev/null || true
    fi
    rm -f "$pidfile"
  fi
}

stop_by_pid runtime
stop_by_pid backend
stop_by_pid frontend

# 兜底：按端口清理残留进程
for port in 8090 8000 5173; do
  pids=$(netstat -ano 2>/dev/null | grep -E "LISTENING" | grep -E ":$port\s" | awk '{print $NF}' | sort -u)
  for pid in $pids; do
    echo "==> 清理端口 $port 残留进程 (PID $pid)"
    taskkill //PID "$pid" //F >/dev/null 2>&1 || true
  done
done

echo "已停止全部服务。"
