"""Store case-local customer identity and the optional maker association gate."""
from alembic import op
import sqlalchemy as sa

revision = '004_case_customer_associations'
down_revision = '003_numbered_rules'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    columns = {column['name'] for column in sa.inspect(bind).get_columns('review_tasks')}
    additions = (
        sa.Column('case_customer_no', sa.String(length=32), nullable=True),
        sa.Column('customer_name_zh', sa.String(length=256), nullable=True),
        sa.Column('customer_name_en', sa.String(length=256), nullable=True),
        sa.Column('association_confirmation_required', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('association_data', sa.JSON(), nullable=True),
    )
    for column in additions:
        if column.name not in columns:
            op.add_column('review_tasks', column)
    indexes = {index['name'] for index in sa.inspect(bind).get_indexes('review_tasks')}
    if 'ix_review_tasks_case_customer_no' not in indexes:
        op.create_index('ix_review_tasks_case_customer_no', 'review_tasks', ['case_customer_no'])


def downgrade():
    raise RuntimeError('Preserve case-local customer input and association audit data.')
