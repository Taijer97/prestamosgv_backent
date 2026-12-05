"""sedes por usuario

Cada usuario puede trabajar en varias sedes (`usuario_sucursales`); la sede principal sigue en
`usuarios.sucursal_id` y también figura en la tabla. Los usuarios existentes quedan con su sede principal como
única sede. El permiso `sucursales.todas` (vista consolidada) lo crea el seed al sincronizar el catálogo.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-04 00:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0011'
down_revision: Union[str, Sequence[str], None] = '0010'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'usuario_sucursales',
        sa.Column('usuario_id', sa.Integer(), nullable=False),
        sa.Column('sucursal_id', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(['sucursal_id'], ['sucursales.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['usuario_id'], ['usuarios.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('usuario_id', 'sucursal_id'),
    )
    op.execute(
        "INSERT INTO usuario_sucursales (usuario_id, sucursal_id) "
        "SELECT id, sucursal_id FROM usuarios WHERE sucursal_id IS NOT NULL"
    )


def downgrade() -> None:
    op.drop_table('usuario_sucursales')
