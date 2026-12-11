"""organisation design proposals (spec 16.3)

Revision ID: 0013
Revises: 0012
"""
from alembic import op
import sqlalchemy as sa

revision = '0013'
down_revision = '0012'
branch_labels = None
depends_on = None


def _base():
    return [sa.Column('id', sa.Uuid(), nullable=False), sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint('id')]


def upgrade() -> None:
    op.create_table(
        'org_designs',
        sa.Column('ref', sa.String(length=30), nullable=False),
        sa.Column('name', sa.String(length=200), nullable=False),
        sa.Column('description', sa.String(length=2000), nullable=False),
        sa.Column('status', sa.String(length=10), nullable=False),
        sa.Column('created_by', sa.Uuid(), nullable=False),
        sa.Column('finalised_at', sa.DateTime(timezone=True), nullable=True),
        *_base(),
    )
    op.create_index(op.f('ix_org_designs_ref'), 'org_designs', ['ref'], unique=True)
    op.create_table(
        'org_design_changes',
        sa.Column('design_pk', sa.Uuid(), sa.ForeignKey('org_designs.id'), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False),
        sa.Column('change_type', sa.String(length=40), nullable=False),
        sa.Column('params', sa.JSON(), nullable=False),
        sa.Column('created_by', sa.Uuid(), nullable=False),
        *_base(),
        sa.UniqueConstraint('design_pk', 'seq', name='uq_org_design_change_seq'),
    )
    op.create_index(op.f('ix_org_design_changes_design_pk'), 'org_design_changes', ['design_pk'])


def downgrade() -> None:
    op.drop_index(op.f('ix_org_design_changes_design_pk'), table_name='org_design_changes')
    op.drop_table('org_design_changes')
    op.drop_index(op.f('ix_org_designs_ref'), table_name='org_designs')
    op.drop_table('org_designs')
