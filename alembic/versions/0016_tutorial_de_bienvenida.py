"""tutorial de bienvenida

Guarda cuándo cada usuario vio el tutorial de bienvenida. Los usuarios que ya existían lo verán al ingresar.

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-30 20:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0016'
down_revision: Union[str, Sequence[str], None] = '0015'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("usuarios", sa.Column("tutorial_visto_en", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("usuarios", "tutorial_visto_en")
