"""igv en apartados

Cada apartado guarda si se vende con IGV o exonerado; la venta que se genera al completarlo lo respeta.
Los apartados que ya existían quedan sin valor y usan lo configurado para su sede, como antes.

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-30 22:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0017'
down_revision: Union[str, Sequence[str], None] = '0016'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("apartados", sa.Column("afectacion_igv", sa.String(length=10), nullable=True))


def downgrade() -> None:
    op.drop_column("apartados", "afectacion_igv")
