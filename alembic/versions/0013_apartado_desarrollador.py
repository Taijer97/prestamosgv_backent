"""apartado desarrollador

Ajustes del apartado Desarrollador: qué apartados están habilitados, sus marcadores (Nuevo, En desarrollo, Beta,
Mantenimiento) y el aviso global. El permiso `desarrollador.gestionar` lo crea el seed al sincronizar el catálogo.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-30 12:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0013'
down_revision: Union[str, Sequence[str], None] = '0012'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'ajustes_desarrollo',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('apartados', sa.JSON(), nullable=False),
        sa.Column('aviso_activo', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('aviso_texto', sa.String(length=300), nullable=True),
        sa.Column('aviso_nivel', sa.String(length=10), nullable=False, server_default='info'),
        sa.Column('creado_en', sa.DateTime(), nullable=False),
        sa.Column('actualizado_en', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )


def downgrade() -> None:
    op.drop_table('ajustes_desarrollo')
