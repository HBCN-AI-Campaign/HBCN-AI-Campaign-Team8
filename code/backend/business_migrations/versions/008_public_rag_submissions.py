"""Create the audit table for Maker-to-shared-RAG approval requests."""
from alembic import op
import sqlalchemy as sa

revision = '008_public_rag_submissions'
down_revision = '007_review_model_settings'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if 'assistant_rag_public_submissions' not in set(inspector.get_table_names()):
        op.create_table(
            'assistant_rag_public_submissions',
            sa.Column('id', sa.String(36), primary_key=True),
            sa.Column('owner_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
            sa.Column('personal_document_id', sa.String(36), nullable=False),
            sa.Column('content_sha256', sa.String(64), nullable=False),
            sa.Column('title', sa.String(512), nullable=False),
            sa.Column('scope', sa.String(32), nullable=False),
            sa.Column('status', sa.String(24), nullable=False),
            sa.Column('shared_document_id', sa.String(36), nullable=True),
            sa.Column('reviewer_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
            sa.Column('reviewer_name', sa.String(128), nullable=True),
            sa.Column('rejection_reason', sa.Text(), nullable=False),
            sa.Column('events', sa.JSON(), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint('owner_id', 'personal_document_id',
                                name='uq_rag_public_submission_owner_doc'),
        )
    indexes = {item['name'] for item in sa.inspect(bind).get_indexes('assistant_rag_public_submissions')}
    if 'ix_rag_public_submission_status' not in indexes:
        op.create_index('ix_rag_public_submission_status', 'assistant_rag_public_submissions',
                        ['status', 'updated_at'])


def downgrade():
    raise RuntimeError('Preserve public-library approval requests and audit history.')
