"""Numbered rule details and persisted not-applicable results."""
from alembic import op
import sqlalchemy as sa

revision = '003_numbered_rules'
down_revision = '002_execution_requests'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    columns = {column['name'] for column in sa.inspect(bind).get_columns('check_results')}
    # New databases already have these columns from metadata.create_all;
    # existing databases receive the same schema via this migration.
    for name in ('rule_no', 'sub_no'):
        if name not in columns:
            op.add_column('check_results', sa.Column(name, sa.Integer(), nullable=False, server_default='0'))
    if bind.dialect.name == 'postgresql':
        schema = bind.execute(sa.text('SELECT current_schema()')).scalar_one()
        enum_name = sa.inspect(bind).get_columns('check_results')
        enum_type = next(column['type'] for column in enum_name if column['name'] == 'status')
        if isinstance(enum_type, sa.Enum):
            quote = bind.dialect.identifier_preparer.quote
            # This migration only adds the enum label; new SKIP writes start
            # after the migration transaction commits.
            op.execute(f'ALTER TYPE {quote(schema)}.{quote(enum_type.name)} ADD VALUE IF NOT EXISTS \'SKIP\'')


def downgrade():
    raise RuntimeError('Preserve recorded rule detail and review audit.')
