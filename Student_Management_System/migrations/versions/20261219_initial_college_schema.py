"""Create the college management schema without dropping legacy tables.

Revision ID: 20261219_initial
Revises:
Create Date: 2026-12-19
"""

from alembic import op

revision = "20261219_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    # The original project already has students, attendance, and results tables.
    # create_all(checkfirst=True) adds the ORM tables while leaving those rows
    # and existing table definitions untouched.
    from sms.extensions import db

    db.metadata.create_all(bind=op.get_bind(), checkfirst=True)


def downgrade():
    # This baseline can run against an existing student database. Dropping its
    # tables here would destroy pre-existing records, so the baseline is kept.
    pass
