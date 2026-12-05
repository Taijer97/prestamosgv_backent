from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.core.tiempo import ahora
from app.models.base import BigIntPK


class Bitacora(Base):
    """Registro de auditoría: quién hizo qué, cuándo y desde dónde."""

    __tablename__ = "bitacora"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    fecha: Mapped[datetime] = mapped_column(DateTime, default=ahora, index=True, nullable=False)
    usuario_id: Mapped[int | None] = mapped_column(ForeignKey("usuarios.id"), index=True)
    sucursal_id: Mapped[int | None] = mapped_column(ForeignKey("sucursales.id"))
    accion: Mapped[str] = mapped_column(String(30), index=True, nullable=False)
    entidad: Mapped[str] = mapped_column(String(50), index=True, nullable=False)
    entidad_id: Mapped[str | None] = mapped_column(String(50))
    descripcion: Mapped[str | None] = mapped_column(String(300))
    datos_antes: Mapped[dict | None] = mapped_column(JSON)
    datos_despues: Mapped[dict | None] = mapped_column(JSON)
    ip: Mapped[str | None] = mapped_column(String(45))
    user_agent: Mapped[str | None] = mapped_column(String(255))

    usuario: Mapped["Usuario | None"] = relationship(lazy="joined")  # noqa: F821
