"""Persistent business-review model choice; no changes to old runs."""
from alembic import op
import sqlalchemy as sa

revision = '007_review_model_settings'
down_revision = '006_assigned_reviewer'
branch_labels = None
depends_on = None


def upgrade():
    if not sa.inspect(op.get_bind()).has_table('review_model_settings'):
        op.create_table('review_model_settings',
            sa.Column('key', sa.String(32), primary_key=True),
            sa.Column('model', sa.String(64), nullable=False),
            sa.Column('actor_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False))


def downgrade():
    raise RuntimeError('Keep the saved model selection.')
