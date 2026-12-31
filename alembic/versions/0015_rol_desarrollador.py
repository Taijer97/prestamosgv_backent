"""rol desarrollador

Rol Desarrollador protegido como el Administrador: único con el apartado Desarrollador y la auditoría. Si ya
existía un rol llamado «Desarrollador», se convierte (conserva sus usuarios). Los permisos exclusivos se quitan de
los demás roles.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-30 18:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0015'
down_revision: Union[str, Sequence[str], None] = '0014'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

EXCLUSIVOS = ("desarrollador.gestionar", "auditoria.ver")
DESCRIPCION = "Acceso total al sistema, más el apartado Desarrollador y la auditoría"


def upgrade() -> None:
    op.add_column("roles", sa.Column("es_desarrollador", sa.Boolean(), nullable=False, server_default=sa.false()))
    con = op.get_bind()
    rol_id = con.execute(sa.text("SELECT id FROM roles WHERE nombre = 'Desarrollador'")).scalar()
    if rol_id is None:
        con.execute(sa.text(
            "INSERT INTO roles (nombre, descripcion, es_sistema, es_desarrollador, activo, creado_en, actualizado_en) "
            "VALUES ('Desarrollador', :d, :v, :v, :v, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"), {"d": DESCRIPCION, "v": True})
    else:
        con.execute(sa.text("UPDATE roles SET es_sistema = :v, es_desarrollador = :v, activo = :v, descripcion = :d "
                            "WHERE id = :id"), {"v": True, "d": DESCRIPCION, "id": rol_id})
        con.execute(sa.text("DELETE FROM rol_permisos WHERE rol_id = :id"), {"id": rol_id})
    con.execute(sa.text(
        "DELETE FROM rol_permisos WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo IN :c)"
    ).bindparams(sa.bindparam("c", expanding=True)), {"c": list(EXCLUSIVOS)})


def downgrade() -> None:
    con = op.get_bind()
    con.execute(sa.text("UPDATE roles SET es_sistema = :f WHERE es_desarrollador = :v"), {"f": False, "v": True})
    op.drop_column("roles", "es_desarrollador")
