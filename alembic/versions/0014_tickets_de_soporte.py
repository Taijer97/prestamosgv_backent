"""tickets de soporte

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-30 15:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0014'
down_revision: Union[str, Sequence[str], None] = '0013'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ID = sa.BigInteger().with_variant(sa.Integer(), 'sqlite')


def upgrade() -> None:
    op.create_table(
        'tickets_soporte',
        sa.Column('id', ID, autoincrement=True, nullable=False),
        sa.Column('usuario_id', sa.Integer(), nullable=False),
        sa.Column('sucursal_id', sa.Integer(), nullable=True),
        sa.Column('titulo', sa.String(length=150), nullable=False),
        sa.Column('descripcion', sa.Text(), nullable=False),
        sa.Column('categoria', sa.String(length=10), nullable=False),
        sa.Column('prioridad', sa.String(length=10), nullable=False),
        sa.Column('estado', sa.String(length=12), nullable=False),
        sa.Column('pagina', sa.String(length=200), nullable=True),
        sa.Column('cerrado_en', sa.DateTime(), nullable=True),
        sa.Column('creado_en', sa.DateTime(), nullable=False),
        sa.Column('actualizado_en', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['usuario_id'], ['usuarios.id'], name='fk_tickets_usuario'),
        sa.ForeignKeyConstraint(['sucursal_id'], ['sucursales.id'], name='fk_tickets_sucursal'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_tickets_soporte_usuario_id', 'tickets_soporte', ['usuario_id'])
    op.create_index('ix_tickets_soporte_estado', 'tickets_soporte', ['estado'])
    op.create_table(
        'ticket_respuestas',
        sa.Column('id', ID, autoincrement=True, nullable=False),
        sa.Column('ticket_id', ID, nullable=False),
        sa.Column('usuario_id', sa.Integer(), nullable=False),
        sa.Column('mensaje', sa.Text(), nullable=False),
        sa.Column('de_soporte', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('creado_en', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['ticket_id'], ['tickets_soporte.id'], name='fk_respuestas_ticket', ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['usuario_id'], ['usuarios.id'], name='fk_respuestas_usuario'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_ticket_respuestas_ticket_id', 'ticket_respuestas', ['ticket_id'])
    op.create_table(
        'ticket_adjuntos',
        sa.Column('id', ID, autoincrement=True, nullable=False),
        sa.Column('ticket_id', ID, nullable=False),
        sa.Column('respuesta_id', ID, nullable=True),
        sa.Column('archivo', sa.String(length=60), nullable=False),
        sa.Column('creado_en', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['ticket_id'], ['tickets_soporte.id'], name='fk_adjuntos_ticket', ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['respuesta_id'], ['ticket_respuestas.id'], name='fk_adjuntos_respuesta', ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('archivo', name='uq_ticket_adjuntos_archivo'),
    )
    op.create_index('ix_ticket_adjuntos_ticket_id', 'ticket_adjuntos', ['ticket_id'])


def downgrade() -> None:
    op.drop_table('ticket_adjuntos')
    op.drop_table('ticket_respuestas')
    op.drop_table('tickets_soporte')
