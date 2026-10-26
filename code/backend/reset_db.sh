#!/usr/bin/env bash
# 重置数据库：停后端 → 删库 → 清 uploads → 播种 → 重启后端
set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
DB="$SCRIPT_DIR/loan_review.db"

# 找可用的 Python（优先用项目 venv，且必须能 import sqlalchemy）
PYTHON=""
for candidate in \
    "${VIRTUAL_ENV:+$VIRTUAL_ENV/bin/python}" \
    "$SCRIPT_DIR/../.venv/bin/python" \
    "$SCRIPT_DIR/.venv/bin/python" \
    "$SCRIPT_DIR/../../.venv/bin/python" \
    "$SCRIPT_DIR/../../../.venv/bin/python" \
    "$SCRIPT_DIR/../../../../.venv/bin/python" \
    "python3" "python"; do
    [ -z "$candidate" ] && continue
    # 允许候选是绝对路径（文件存在）或 PATH 中的命令
    if [ -x "$candidate" ] || command -v "$candidate" >/dev/null 2>&1; then
        if "$candidate" -c "import sqlalchemy" >/dev/null 2>&1; then
            PYTHON="$candidate"
            break
        fi
    fi
done

if [ -z "$PYTHON" ]; then
    echo "❌ 找不到装有 sqlalchemy 的 Python（请激活项目 venv 后重试）" >&2
    exit 1
fi
echo "🐍 使用 Python: $PYTHON"

# 停后端（如果在跑）
BACKEND_PID=$(lsof -ti :8000 2>/dev/null || true)
if [ -n "$BACKEND_PID" ]; then
    echo "⏹  停止后端 (PID $BACKEND_PID)..."
    kill "$BACKEND_PID"
    sleep 1
fi

# 删库
echo "🗑  删除数据库..."
rm -f "$DB"

# 清 uploads
echo "🗂  清空 uploads/..."
rm -rf "$SCRIPT_DIR/uploads"
mkdir -p "$SCRIPT_DIR/uploads"

# 播种（按 ORM 模型 Base.metadata.create_all 建表 + 写入种子数据）
# 说明：建表依据是 app/models.py（已与 database/schema_postgres.sql 对齐）。
#       改了 SQL 后同步改 ORM，再跑本脚本删库重建即可得到新结构。
echo "🌱 重新播种..."
cd "$SCRIPT_DIR"
# 完整日志留到文件，终端只显示 ✓/· 摘要行；不要让 grep 的退出码中断脚本
SEED_LOG="$(mktemp -t reset_db_seed.XXXXXX.log)"
if ! "$PYTHON" -m app.seed >"$SEED_LOG" 2>&1; then
    echo "❌ 播种失败，完整日志见：$SEED_LOG" >&2
    tail -n 30 "$SEED_LOG" >&2
    exit 1
fi
grep -E "^[✓·]" "$SEED_LOG" || true

# 建表校验：确认核心表确实建出来了
TABLE_COUNT=$("$PYTHON" - <<'PY'
import sqlite3, pathlib
db = pathlib.Path("loan_review.db")
if not db.exists():
    print(0)
else:
    con = sqlite3.connect(db)
    print(len(con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()))
PY
)
if [ "$TABLE_COUNT" -lt 1 ]; then
    echo "❌ 重建后未发现任何表，完整日志见：$SEED_LOG" >&2
    exit 1
fi

echo "✅ 数据库已重置（共 $TABLE_COUNT 张表，请手动重启后端）"
