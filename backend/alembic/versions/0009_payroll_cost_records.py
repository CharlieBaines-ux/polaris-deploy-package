"""finance payroll cost records

Revision ID: 0009
Revises: 0008
"""
from alembic import op
import sqlalchemy as sa

revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None

_MONEY = [sa.Column(n, sa.Numeric(precision=14, scale=2), nullable=False) for n in (
    'base_pay', 'employer_social_security', 'employer_pension', 'bonus', 'benefits',
    'other_allowances', 'other_employment_costs')]


def upgrade() -> None:
    op.create_table(
        'payroll_cost_records',
        sa.Column('employee_id', sa.String(length=50), nullable=False),
        sa.Column('period', sa.Date(), nullable=False),
        sa.Column('currency_code', sa.String(length=3), nullable=False),
        *_MONEY,
        sa.Column('total_cost', sa.Numeric(precision=15, scale=2), nullable=False),
        sa.Column('source', sa.String(length=100), nullable=False),
        sa.Column('uploaded_by', sa.Uuid(), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('employee_id', 'period', name='uq_payroll_employee_period'),
    )
    op.create_index(op.f('ix_payroll_cost_records_employee_id'), 'payroll_cost_records', ['employee_id'])
    op.create_index(op.f('ix_payroll_cost_records_period'), 'payroll_cost_records', ['period'])


def downgrade() -> None:
    op.drop_index(op.f('ix_payroll_cost_records_period'), table_name='payroll_cost_records')
    op.drop_index(op.f('ix_payroll_cost_records_employee_id'), table_name='payroll_cost_records')
    op.drop_table('payroll_cost_records')
