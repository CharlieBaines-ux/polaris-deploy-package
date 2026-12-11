"""division-level user scope (SLT members manage a division)

Revision ID: 0014
Revises: 0013
"""
from alembic import op
import sqlalchemy as sa

revision = '0014'
down_revision = '0013'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('user_scope_assignments') as batch:
        batch.add_column(sa.Column('division_id', sa.Uuid(), nullable=True))
        batch.create_foreign_key('fk_user_scope_division', 'divisions', ['division_id'], ['id'])


def downgrade() -> None:
    # Division rows would turn into whole-business-unit rows (widening SLT access) once the column is gone: drop them.
    op.execute('DELETE FROM user_scope_assignments WHERE division_id IS NOT NULL')
    with op.batch_alter_table('user_scope_assignments') as batch:
        batch.drop_constraint('fk_user_scope_division', type_='foreignkey')
        batch.drop_column('division_id')
