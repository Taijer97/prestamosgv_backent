"""entrega voluntaria de empenos (remate anticipado)

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-29 00:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0009'
down_revision: Union[str, Sequence[str], None] = '0008'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DINERO = sa.Numeric(precision=12, scale=2)


def upgrade() -> None:
    op.create_table(
        'empeno_entregas',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('empeno_id', sa.Integer(), nullable=False),
        sa.Column('usuario_id', sa.Integer(), nullable=False),
        sa.Column('autorizado_por_id', sa.Integer(), nullable=True),
        sa.Column('fecha', sa.DateTime(), nullable=False),
        sa.Column('motivo', sa.String(length=300), nullable=False),
        sa.Column('capital', DINERO, nullable=False),
        sa.Column('interes', DINERO, nullable=False),
        sa.Column('mora', DINERO, nullable=False),
        sa.Column('deuda', DINERO, nullable=False),
        sa.Column('valor_tasacion', DINERO, nullable=False),
        sa.Column('diferencia', DINERO, nullable=False),
        sa.Column('metodo_pago', sa.String(length=20), nullable=True),
        sa.Column('referencia', sa.String(length=60), nullable=True),
        sa.Column('gasto_id', sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(['empeno_id'], ['empenos.id']),
        sa.ForeignKeyConstraint(['usuario_id'], ['usuarios.id']),
        sa.ForeignKeyConstraint(['autorizado_por_id'], ['usuarios.id']),
        sa.ForeignKeyConstraint(['gasto_id'], ['gastos.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('empeno_id'),
    )


def downgrade() -> None:
    op.drop_table('empeno_entregas')
