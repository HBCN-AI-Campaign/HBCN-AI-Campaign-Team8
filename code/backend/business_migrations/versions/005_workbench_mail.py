"""Persist formal mail versions and checker review records."""
from alembic import op

from app import models  # Register the referenced business tables.
from app.database import Base
from app.workbench_mail_models import WorkbenchMailState, WorkbenchMailVersion, WorkbenchMailReview

revision = '005_workbench_mail'
down_revision = '004_case_customer_associations'
branch_labels = None
depends_on = None


def upgrade():
    Base.metadata.create_all(bind=op.get_bind(), tables=[
        WorkbenchMailVersion.__table__, WorkbenchMailState.__table__, WorkbenchMailReview.__table__,
    ], checkfirst=True)


def downgrade():
    raise RuntimeError('Preserve formal mail versions and checker review audit records.')
