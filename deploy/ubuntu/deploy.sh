#!/usr/bin/env bash
# ============================================================================
# HBCN-AI-Campaign-Team8 · Ubuntu 部署脚本（两套完整业务实例 + nginx 反代）
#
# 架构：
#   实例 A（如「测试」）: backend :8001  + 前端静态 /opt/hbcn/instance-a/dist
#   实例 B（如「生产」）: backend :8002  + 前端静态 /opt/hbcn/instance-b/dist
#   nginx 分别反代到两个实例（按域名或路径区分）
#
# 管理方式：nohup + PID 文件（裸脚本，非 systemd）
# 前端：npm run build 产出 dist/，由 nginx 托管静态文件
#
# 用法：
#   bash deploy.sh install            # 安装依赖（python venv + npm ci）
#   bash deploy.sh build              # 构建两套前端
#   bash deploy.sh start              # 启动两套 backend
#   bash deploy.sh stop               # 停止两套 backend
#   bash deploy.sh restart            # 重启两套 backend
#   bash deploy.sh status             # 查看运行状态
#   bash deploy.sh nginx-config       # 生成 nginx 配置到 ./nginx/
# ============================================================================

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# 仓库根目录（deploy/ubuntu 的上级上级）
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
CODE_DIR="$REPO_ROOT/code"

# ============ 可配置项 ============
APP_USER="${APP_USER:-$USER}"
INSTALL_BASE="${INSTALL_BASE:-/opt/hbcn}"
LOG_DIR="$INSTALL_BASE/logs"
RUN_DIR="$INSTALL_BASE/run"

# 两套实例定义：name|port|frontend_static_dir
declare -a INSTANCES=(
  "A|8001|$INSTALL_BASE/instance-a/dist"
  "B|8002|$INSTALL_BASE/instance-b/dist"
)

# 默认域名/路径（nginx 用）
DOMAIN_A="${DOMAIN_A:-app-a.example.com}"
DOMAIN_B="${DOMAIN_B:-app-b.example.com}"

info()  { echo -e "\033[1;36m[部署]\033[0m $*"; }
warn()  { echo -e "\033[1;33m[提示]\033[0m $*"; }
error() { echo -e "\033[1;31m[错误]\033[0m $*"; exit 1; }

# 检查 root（写 /opt 需要）
require_root() {
  if [ "$(id -u)" -ne 0 ]; then
    error "此操作需要 root 权限，请用 sudo 运行：sudo bash deploy.sh $1"
  fi
}

# 解析实例配置
parse_instance() {
  local spec="$1"
  IFS='|' read -r name port static_dir <<< "$spec"
}

# 获取某实例 backend 的 PID
backend_pid() {
  local port="$1"
  cat "$RUN_DIR/backend-$port.pid" 2>/dev/null || echo ""
}

# ---------- install ----------
do_install() {
  info "安装依赖（python venv + npm）..."

  # Python 依赖（两套 backend 共用同一个 venv，代码相同）
  local venv="$CODE_DIR/backend/.venv"
  if [ ! -d "$venv" ]; then
    info "创建 backend 虚拟环境..."
    python3 -m venv "$venv"
  fi
  "$venv/bin/python" -m pip install --upgrade pip >/dev/null
  "$venv/bin/python" -m pip install -r "$CODE_DIR/backend/requirements.txt"
  info "backend 依赖安装完成"

  # 前端依赖
  if [ ! -d "$CODE_DIR/frontend/node_modules" ]; then
    info "安装前端依赖（npm ci）..."
    (cd "$CODE_DIR/frontend" && npm ci)
  else
    info "前端依赖已存在，跳过"
  fi

  # 创建目录结构
  require_root install
  mkdir -p "$INSTALL_BASE/logs" "$INSTALL_BASE/run"
  chown -R "$APP_USER" "$INSTALL_BASE" 2>/dev/null || true
  info "目录就绪：$INSTALL_BASE"
}

# ---------- build ----------
do_build() {
  info "构建前端生产产物..."
  (cd "$CODE_DIR/frontend" && npm run build)
  local dist="$CODE_DIR/frontend/dist"
  [ -d "$dist" ] || error "前端构建失败，未找到 dist/"

  require_root build
  for spec in "${INSTANCES[@]}"; do
    parse_instance "$spec"
    info "部署前端静态到 $static_dir"
    mkdir -p "$static_dir"
    rm -rf "$static_dir"/*
    cp -r "$dist"/. "$static_dir"/
    chown -R "$APP_USER" "$(dirname "$static_dir")" 2>/dev/null || true
  done
  info "前端构建完成"
}

# ---------- start ----------
do_start() {
  mkdir -p "$LOG_DIR" "$RUN_DIR"
  local venv="$CODE_DIR/backend/.venv/bin/python"

  for spec in "${INSTANCES[@]}"; do
    parse_instance "$spec"
    local pid; pid="$(backend_pid "$port")"
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
      warn "实例 $name backend 已在运行（:${port}，PID $pid），跳过"
      continue
    fi

    # 每个实例用独立的 SQLite 库（DATABASE_URL 环境变量指向独立文件）
    local db_url="sqlite:///$INSTALL_BASE/db/instance-${name}.db"
    mkdir -p "$INSTALL_BASE/db"

    # 先播种（seed 内部 create_all 建表 + 空库时插入种子数据，幂等）
    info "初始化实例 $name 种子数据..."
    cd "$CODE_DIR/backend"
    DATABASE_URL="$db_url" "$venv" -m app.seed >/dev/null 2>&1 || \
      warn "实例 $name seed 失败（可能已初始化）"

    info "启动实例 $name backend（:${port}）..."
    cd "$CODE_DIR/backend"
    DATABASE_URL="$db_url" \
      nohup "$venv" -m uvicorn app.main:app \
        --host 127.0.0.1 --port "$port" \
        > "$LOG_DIR/backend-$name.log" 2>&1 &
    echo $! > "$RUN_DIR/backend-$port.pid"

    # 等待服务起来
    sleep 2
    info "实例 $name backend 已启动，PID $(cat "$RUN_DIR/backend-$port.pid")"
  done
}

# ---------- stop ----------
do_stop() {
  for spec in "${INSTANCES[@]}"; do
    parse_instance "$spec"
    local pid; pid="$(backend_pid "$port")"
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
      info "停止实例 $name backend（PID $pid）..."
      kill "$pid"
      rm -f "$RUN_DIR/backend-$port.pid"
    else
      warn "实例 $name backend 未在运行"
    fi
  done
}

# ---------- status ----------
do_status() {
  for spec in "${INSTANCES[@]}"; do
    parse_instance "$spec"
    local pid; pid="$(backend_pid "$port")"
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
      echo -e "实例 $name : \033[32m运行中\033[0m  backend http://127.0.0.1:$port (PID $pid)"
    else
      echo -e "实例 $name : \033[31m未运行\033[0m  backend http://127.0.0.1:$port"
    fi
  done
}

# ---------- nginx-config ----------
do_nginx_config() {
  local out="$SCRIPT_DIR/nginx"
  mkdir -p "$out"
  info "生成 nginx 配置到 $out/"

  for spec in "${INSTANCES[@]}"; do
    parse_instance "$spec"
    local domain
    if [ "$name" = "A" ]; then domain="$DOMAIN_A"; else domain="$DOMAIN_B"; fi

    cat > "$out/hbcn-instance-${name}.conf" <<EOF
# HBCN 实例 $name —— 由 deploy.sh 生成
server {
    listen 80;
    server_name ${domain};

    # 前端静态文件
    root ${static_dir};
    index index.html;

    # 前端路由（React Router history 模式）回退到 index.html
    location / {
        try_files \$uri \$uri/ /index.html;
    }

    # 后端 API 反向代理
    location /api/ {
        proxy_pass http://127.0.0.1:${port};
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;

        # SSE 长连接（助手流式响应）
        proxy_buffering off;
        proxy_read_timeout 3600s;
        proxy_http_version 1.1;
        proxy_set_header Connection '';
    }

    # 样本 PDF 原件
    location /pdf/ {
        proxy_pass http://127.0.0.1:${port};
        proxy_set_header Host \$host;
    }

    # 上传件原件
    location /uploads/ {
        proxy_pass http://127.0.0.1:${port};
        proxy_set_header Host \$host;
    }

    # 静态资源缓存
    location /assets/ {
        expires 30d;
        add_header Cache-Control "public, immutable";
    }
}
EOF
    info "  已生成 nginx/hbcn-instance-${name}.conf（域名 ${domain}）"
  done

  echo ""
  info "启用方式（二选一）："
  echo "  # 方式1：域名解析到本机后，拷贝到 sites-available 并软链"
  echo "  sudo cp $out/hbcn-instance-*.conf /etc/nginx/sites-available/"
  echo "  sudo ln -s /etc/nginx/sites-available/hbcn-instance-A.conf /etc/nginx/sites-enabled/"
  echo "  sudo ln -s /etc/nginx/sites-available/hbcn-instance-B.conf /etc/nginx/sites-enabled/"
  echo "  sudo nginx -t && sudo systemctl reload nginx"
  echo ""
  echo "  # 方式2：按路径区分（同一域名，/a 与 /b）——需手动改 location 前缀"
}

# ---------- 主入口 ----------
case "${1:-}" in
  install)      do_install ;;
  build)        do_build ;;
  start)        do_start ;;
  stop)         do_stop ;;
  restart)      do_stop; do_start ;;
  status)       do_status ;;
  nginx-config) do_nginx_config ;;
  *)
    echo "用法：bash deploy.sh {install|build|start|stop|restart|status|nginx-config}"
    echo ""
    echo "  install       安装依赖（需 root，会写 /opt/hbcn）"
    echo "  build         构建前端并部署静态文件到两实例目录（需 root）"
    echo "  start         启动两套 backend"
    echo "  stop          停止两套 backend"
    echo "  restart       重启两套 backend"
    echo "  status        查看运行状态"
    echo "  nginx-config  生成 nginx 反代配置"
    echo ""
    echo "环境变量："
    echo "  INSTALL_BASE  安装根目录（默认 /opt/hbcn）"
    echo "  DOMAIN_A      实例 A 域名（默认 app-a.example.com）"
    echo "  DOMAIN_B      实例 B 域名（默认 app-b.example.com）"
    exit 1
    ;;
esac
