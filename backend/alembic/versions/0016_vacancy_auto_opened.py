"""vacancies opened automatically when a role is approved

Revision ID: 0016
Revises: 0015
"""
from alembic import op
import sqlalchemy as sa

revision = '0016'
down_revision = '0015'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('vacancies') as batch:
        batch.add_column(sa.Column('auto_opened', sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    with op.batch_alter_table('vacancies') as batch:
        batch.drop_column('auto_opened')
