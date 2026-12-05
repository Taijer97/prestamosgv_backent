from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Integer
from sqlalchemy.orm import Mapped, mapped_column

from app.core.tiempo import ahora

# BIGINT en MySQL; INTEGER en SQLite (para que el autoincremento funcione en tests)
BigIntPK = BigInteger().with_variant(Integer, "sqlite")


class TimestampMixin:
    creado_en: Mapped[datetime] = mapped_column(DateTime, default=ahora, nullable=False)
    actualizado_en: Mapped[datetime] = mapped_column(
        DateTime, default=ahora, onupdate=ahora, nullable=False
    )
