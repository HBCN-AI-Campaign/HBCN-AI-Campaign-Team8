"""Execution identity/results only; job lifecycle is owned by Procrastinate."""
from alembic import op
import sqlalchemy as sa

revision = '002_execution_requests'
down_revision = '001_supplement_batches'
branch_labels = None
depends_on = None


def upgrade():
    from app.models import ExecutionRequest
    ExecutionRequest.__table__.create(bind=op.get_bind(), checkfirst=True)


def downgrade():
    raise RuntimeError('Retain execution identities and audit; application rollback must preserve new facts')
