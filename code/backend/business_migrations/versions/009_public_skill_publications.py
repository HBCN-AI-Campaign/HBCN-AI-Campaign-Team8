"""Persist frozen personal-skill requests and approved instruction snapshots."""
from alembic import op
import sqlalchemy as sa

revision = '009_public_skill_publications'
down_revision = '008_public_rag_submissions'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    if not sa.inspect(bind).has_table('assistant_skill_publications'):
        op.create_table('assistant_skill_publications',
            sa.Column('id', sa.String(36), primary_key=True),
            sa.Column('owner_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
            sa.Column('submitter_name', sa.String(128), nullable=False),
            sa.Column('skill_id', sa.String(64), nullable=False),
            sa.Column('revision', sa.Integer(), nullable=False),
            sa.Column('document', sa.Text(), nullable=False),
            sa.Column('content_sha256', sa.String(64), nullable=False),
            sa.Column('status', sa.String(24), nullable=False),
            sa.Column('reviewer_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
            sa.Column('reviewer_name', sa.String(128), nullable=True),
            sa.Column('review_reason', sa.Text(), nullable=False),
            sa.Column('public_skill_id', sa.String(64), nullable=True, unique=True),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
            sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True))
    indexes = {index['name'] for index in sa.inspect(bind).get_indexes('assistant_skill_publications')}
    if 'ix_skill_publication_status' not in indexes:
        op.create_index('ix_skill_publication_status', 'assistant_skill_publications', ['status', 'created_at'])


def downgrade():
    raise RuntimeError('Preserve approved skill snapshots and review history.')
