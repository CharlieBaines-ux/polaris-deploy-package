"""legal-entity user scope (local HR and local finance)

Revision ID: 0015
Revises: 0014
"""
from alembic import op
import sqlalchemy as sa

revision = '0015'
down_revision = '0014'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('user_scope_assignments') as batch:
        batch.add_column(sa.Column('legal_entity_id', sa.Uuid(), nullable=True))
        batch.create_foreign_key('fk_user_scope_entity', 'legal_entities', ['legal_entity_id'], ['id'])
        batch.alter_column('business_unit_id', existing_type=sa.Uuid(), nullable=True)


def downgrade() -> None:
    # Entity rows have no business unit and would become invalid; they are dropped (access removed, never widened).
    op.execute('DELETE FROM user_scope_assignments WHERE legal_entity_id IS NOT NULL')
    # The older code does not know the local roles: leave those logins with no access rather than failing them.
    op.execute("UPDATE users SET role = 'viewer' WHERE role IN ('local_hr', 'local_finance')")
    with op.batch_alter_table('user_scope_assignments') as batch:
        batch.alter_column('business_unit_id', existing_type=sa.Uuid(), nullable=False)
        batch.drop_constraint('fk_user_scope_entity', type_='foreignkey')
        batch.drop_column('legal_entity_id')
