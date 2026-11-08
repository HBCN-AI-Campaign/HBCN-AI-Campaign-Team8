"""Add the assigned-reviewer gate and align default account naming.

1. 经办人（owner）提交终审时选定一名复核者，写入 review_tasks.assigned_reviewer_id。
   被指派复核者对任务只读，额外拥有「终审决定」（退回经办人 / 微调最终结论草稿并放行归档）。
   为空表示该任务尚未提交终审。
2. 统一默认账号命名：把历史库里的 operator/reviewer 重命名为 maker/checker，
   让所有人的环境与种子脚本（app/seed.py）、README 一致。只改 username / display_name，
   不动密码（旧库用户可能已自行改密；新库请用 `python -m app.seed` 初始化）。
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import text

revision = '006_assigned_reviewer'
down_revision = '005_workbench_mail'
branch_labels = None
depends_on = None

# 旧账号 → 新账号（统一命名）。仅更名，不重置密码。
_ACCOUNT_RENAMES = (
    ('operator', 'maker', '张三'),
    ('reviewer', 'checker', '李四'),
)


def _align_default_accounts(bind):
    """把历史库里的 operator/reviewer 更名为 maker/checker（幂等，防唯一键冲突）。"""
    for old_name, new_name, display_name in _ACCOUNT_RENAMES:
        taken = bind.execute(
            text("SELECT 1 FROM users WHERE username = :n"), {'n': new_name}
        ).first()
        if taken:
            continue  # 目标名已存在（已迁移或人工建好）→ 跳过，避免 UNIQUE 冲突
        bind.execute(
            text("UPDATE users SET username = :new, display_name = :disp "
                 "WHERE username = :old"),
            {'new': new_name, 'disp': display_name, 'old': old_name},
        )


def upgrade():
    bind = op.get_bind()
    columns = {column['name'] for column in sa.inspect(bind).get_columns('review_tasks')}
    if 'assigned_reviewer_id' not in columns:
        op.add_column(
            'review_tasks',
            sa.Column('assigned_reviewer_id', sa.Integer(), nullable=True),
        )
    indexes = {index['name'] for index in sa.inspect(bind).get_indexes('review_tasks')}
    if 'ix_review_tasks_assigned_reviewer_id' not in indexes:
        op.create_index(
            'ix_review_tasks_assigned_reviewer_id',
            'review_tasks',
            ['assigned_reviewer_id'],
        )
    # 外键指向 users.id；仅 PostgreSQL 建外键，SQLite 隔离测试库忽略。
    if bind.dialect.name == 'postgresql':
        fks = {fk['name'] for fk in sa.inspect(bind).get_foreign_keys('review_tasks')}
        if 'fk_review_tasks_assigned_reviewer_id_users' not in fks:
            op.create_foreign_key(
                'fk_review_tasks_assigned_reviewer_id_users',
                'review_tasks', 'users',
                ['assigned_reviewer_id'], ['id'],
            )

    # 统一默认账号命名（operator/reviewer → maker/checker）。
    _align_default_accounts(bind)


def downgrade():
    raise RuntimeError('Preserve assigned-reviewer audit trail and account renaming.')
