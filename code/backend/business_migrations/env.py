"""Explicit business migrations, separate from the assistant schema version."""
from alembic import context
from app.database import engine

if context.is_offline_mode():
    raise RuntimeError('Business migrations inspect the existing schema; run against an isolated copy before the target database.')


def run(connection):
    context.configure(connection=connection, version_table='business_alembic_version')
    with context.begin_transaction():
        context.run_migrations()


provided = context.config.attributes.get('connection')
if provided is not None:
    run(provided)
else:
    with engine.connect() as connection:
        run(connection)
