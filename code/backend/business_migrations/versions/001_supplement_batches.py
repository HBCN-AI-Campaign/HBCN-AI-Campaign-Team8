"""Add supplement batches without changing existing material or audit values."""
from alembic import op
import sqlalchemy as sa

revision = '001_supplement_batches'
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    inspector = sa.inspect(connection)
    if 't_supplement' not in inspector.get_table_names():
        op.create_table('t_supplement',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('task_id', sa.Integer(), sa.ForeignKey('review_tasks.id'), nullable=False),
            sa.Column('seq', sa.Integer(), nullable=False),
            sa.Column('supplement_type', sa.String(16), nullable=False),
            sa.Column('require_note', sa.Text()), sa.Column('supply_note', sa.Text()),
            sa.Column('status', sa.String(16), nullable=False),
            sa.Column('supplied_by', sa.Integer(), sa.ForeignKey('users.id')),
            sa.Column('create_time', sa.DateTime(), nullable=False),
            sa.Column('supply_time', sa.DateTime()),
            sa.UniqueConstraint('task_id', 'seq', name='uk_supp_task_seq'))
        op.create_index('ix_t_supplement_task_id', 't_supplement', ['task_id'])
    if 'supplement_id' not in {column['name'] for column in inspector.get_columns('documents')}:
        # Nullable inline REFERENCES works on SQLite and PostgreSQL without rebuilding documents.
        op.execute('ALTER TABLE documents ADD COLUMN supplement_id INTEGER REFERENCES t_supplement(id)')
    if 'ix_documents_supplement_id' not in {index['name'] for index in sa.inspect(connection).get_indexes('documents')}:
        op.create_index('ix_documents_supplement_id', 'documents', ['supplement_id'])


def downgrade():
    raise RuntimeError('Keep supplement batches and their audit history; use an application-only rollback.')
