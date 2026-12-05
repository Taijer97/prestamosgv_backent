"""ingreso con dni y pin

Los usuarios entran con DNI (8 dígitos) y PIN de 6 dígitos. El hash del PIN se guarda en `password_hash`.
Los usuarios existentes quedan sin DNI: el administrador recibe ADMIN_DNI y ADMIN_PIN al correr el seed, y a los
demás se les asigna desde Usuarios (DNI + restablecer PIN).

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-04 00:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0010'
down_revision: Union[str, Sequence[str], None] = '0009'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('usuarios') as tabla:
        tabla.add_column(sa.Column('dni', sa.String(length=8), nullable=True))
        tabla.create_unique_constraint('uq_usuarios_dni', ['dni'])


def downgrade() -> None:
    with op.batch_alter_table('usuarios') as tabla:
        tabla.drop_constraint('uq_usuarios_dni', type_='unique')
        tabla.drop_column('dni')
