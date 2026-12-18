"""Add class assignments, protected attachments, payments, and web push.

Revision ID: 20261219_integrations
Revises: 20261219_initial
Create Date: 2026-12-19
"""

from alembic import op

revision = "20261219_integrations"
down_revision = "20261219_initial"
branch_labels = None
depends_on = None


def upgrade():
    # All additions are new tables. Existing student and attendance rows and
    # the legacy-compatible schema are left untouched.
    from sms.extensions import db

    db.metadata.create_all(bind=op.get_bind(), checkfirst=True)


def downgrade():
    # Payment and upload records may refer to completed work; never silently
    # delete those records during a routine downgrade.
    pass
