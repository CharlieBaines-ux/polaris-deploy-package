"""scenario planning

Revision ID: 0010
Revises: 0009
"""
from alembic import op
import sqlalchemy as sa

revision = '0010'
down_revision = '0009'
branch_labels = None
depends_on = None


def _base():
    return [sa.Column('id', sa.Uuid(), nullable=False), sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint('id')]


def upgrade() -> None:
    op.create_table(
        'scenarios',
        sa.Column('scenario_ref', sa.String(length=30), nullable=False),
        sa.Column('family_ref', sa.String(length=30), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=200), nullable=False),
        sa.Column('description', sa.String(length=2000), nullable=False),
        sa.Column('status', sa.String(length=10), nullable=False),
        sa.Column('confidential', sa.Boolean(), nullable=False),
        sa.Column('start_period', sa.String(length=7), nullable=False),
        sa.Column('horizon_months', sa.Integer(), nullable=False),
        sa.Column('currency_code', sa.String(length=3), nullable=False),
        sa.Column('created_by', sa.Uuid(), nullable=False),
        sa.Column('finalised_at', sa.DateTime(timezone=True), nullable=True),
        *_base(),
        sa.UniqueConstraint('family_ref', 'version', name='uq_scenario_version'),
    )
    op.create_index(op.f('ix_scenarios_scenario_ref'), 'scenarios', ['scenario_ref'], unique=True)
    op.create_index(op.f('ix_scenarios_family_ref'), 'scenarios', ['family_ref'])
    op.create_table(
        'scenario_participants',
        sa.Column('scenario_pk', sa.Uuid(), sa.ForeignKey('scenarios.id'), nullable=False),
        sa.Column('user_id', sa.Uuid(), sa.ForeignKey('users.id'), nullable=False),
        *_base(),
        sa.UniqueConstraint('scenario_pk', 'user_id', name='uq_scenario_participant'),
    )
    op.create_index(op.f('ix_scenario_participants_scenario_pk'), 'scenario_participants', ['scenario_pk'])
    op.create_table(
        'scenario_changes',
        sa.Column('scenario_pk', sa.Uuid(), sa.ForeignKey('scenarios.id'), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False),
        sa.Column('change_type', sa.String(length=40), nullable=False),
        sa.Column('period', sa.String(length=7), nullable=False),
        sa.Column('params', sa.JSON(), nullable=False),
        sa.Column('created_by', sa.Uuid(), nullable=False),
        *_base(),
        sa.UniqueConstraint('scenario_pk', 'seq', name='uq_scenario_change_seq'),
    )
    op.create_index(op.f('ix_scenario_changes_scenario_pk'), 'scenario_changes', ['scenario_pk'])
    op.create_table(
        'scenario_results',
        sa.Column('scenario_pk', sa.Uuid(), sa.ForeignKey('scenarios.id'), nullable=False),
        sa.Column('baseline_as_at', sa.Date(), nullable=False),
        sa.Column('computed_by', sa.Uuid(), nullable=False),
        sa.Column('result', sa.JSON(), nullable=False),
        *_base(),
    )
    op.create_index(op.f('ix_scenario_results_scenario_pk'), 'scenario_results', ['scenario_pk'])


def downgrade() -> None:
    for t in ('scenario_results', 'scenario_changes', 'scenario_participants'):
        op.drop_index(op.f(f'ix_{t}_scenario_pk'), table_name=t)
        op.drop_table(t)
    op.drop_index(op.f('ix_scenarios_family_ref'), table_name='scenarios')
    op.drop_index(op.f('ix_scenarios_scenario_ref'), table_name='scenarios')
    op.drop_table('scenarios')
