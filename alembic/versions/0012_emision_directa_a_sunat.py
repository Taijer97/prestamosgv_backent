"""emision directa a sunat

Reemplaza Nubefact por la emisión directa a SUNAT (SEE - Del Contribuyente):
- `configuracion_sunat`: modo (beta/producción), usuario SOL y certificado digital, cifrados.
- `comprobantes`: notas de crédito (tipo más largo, comprobante de referencia y motivo), XML firmado, CDR y datos de
  la baja (resumen y ticket). Los enlaces de Nubefact se conservan para los comprobantes antiguos.
- `sucursales.codigo_sunat`: código de establecimiento anexo (0000 = domicilio fiscal).
- Se elimina el parámetro `facturacion_proveedor`; el seed agrega las series de notas de crédito.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-30 00:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0012'
down_revision: Union[str, Sequence[str], None] = '0011'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

BINARIO = sa.LargeBinary(length=16 * 1024 * 1024)


def upgrade() -> None:
    op.create_table(
        'configuracion_sunat',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('modo', sa.String(length=10), nullable=False, server_default='BETA'),
        sa.Column('usuario_sol', sa.String(length=30), nullable=True),
        sa.Column('clave_sol', sa.LargeBinary(), nullable=True),
        sa.Column('certificado', sa.LargeBinary(length=1024 * 1024), nullable=True),
        sa.Column('clave_certificado', sa.LargeBinary(), nullable=True),
        sa.Column('certificado_titular', sa.String(length=250), nullable=True),
        sa.Column('certificado_vence', sa.DateTime(), nullable=True),
        sa.Column('certificado_prueba', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('creado_en', sa.DateTime(), nullable=False),
        sa.Column('actualizado_en', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('comprobantes') as t:
        t.alter_column('tipo', existing_type=sa.String(length=10), type_=sa.String(length=15), existing_nullable=False)
        t.add_column(sa.Column('comprobante_ref_id', sa.Integer(), nullable=True))
        t.add_column(sa.Column('motivo_codigo', sa.String(length=2), nullable=True))
        t.add_column(sa.Column('xml', BINARIO, nullable=True))
        t.add_column(sa.Column('cdr', BINARIO, nullable=True))
        t.add_column(sa.Column('resumen_id', sa.String(length=30), nullable=True))
        t.add_column(sa.Column('ticket', sa.String(length=40), nullable=True))
        t.create_foreign_key('fk_comprobantes_referencia', 'comprobantes', ['comprobante_ref_id'], ['id'])
    op.add_column('sucursales', sa.Column('codigo_sunat', sa.String(length=4), nullable=False, server_default='0000'))
    op.execute("DELETE FROM parametros WHERE clave = 'facturacion_proveedor'")


def downgrade() -> None:
    op.drop_column('sucursales', 'codigo_sunat')
    with op.batch_alter_table('comprobantes') as t:
        t.drop_constraint('fk_comprobantes_referencia', type_='foreignkey')
        for columna in ('ticket', 'resumen_id', 'cdr', 'xml', 'motivo_codigo', 'comprobante_ref_id'):
            t.drop_column(columna)
        t.alter_column('tipo', existing_type=sa.String(length=15), type_=sa.String(length=10), existing_nullable=False)
    op.drop_table('configuracion_sunat')
