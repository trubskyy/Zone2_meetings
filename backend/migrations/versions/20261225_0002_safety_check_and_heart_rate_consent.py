"""safety check and heart-rate consent

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-25
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0002'
down_revision: str | None = '0001'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.add_column(sa.Column('safety_check_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('easy_mode', sa.Boolean(), server_default=sa.false(), nullable=False))
        batch_op.add_column(sa.Column('hr_consent_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('hr_consent_version', sa.String(length=16), nullable=True))
        batch_op.add_column(sa.Column('outdoor_notice_at', sa.DateTime(), nullable=True))



def downgrade() -> None:
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.drop_column('outdoor_notice_at')
        batch_op.drop_column('hr_consent_version')
        batch_op.drop_column('hr_consent_at')
        batch_op.drop_column('easy_mode')
        batch_op.drop_column('safety_check_at')

