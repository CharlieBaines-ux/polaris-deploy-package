"""vacancy proposed salary range; offer final salary

Revision ID: 0011
Revises: 0010
"""
from alembic import op
import sqlalchemy as sa

revision = '0011'
down_revision = '0010'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('vacancies', sa.Column('proposed_salary_min', sa.Numeric(14, 2), nullable=True))
    op.add_column('vacancies', sa.Column('proposed_salary_max', sa.Numeric(14, 2), nullable=True))
    op.add_column('offer_versions', sa.Column('final_salary', sa.Numeric(14, 2), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('offer_versions') as b:
        b.drop_column('final_salary')
    with op.batch_alter_table('vacancies') as b:
        b.drop_column('proposed_salary_max')
        b.drop_column('proposed_salary_min')
