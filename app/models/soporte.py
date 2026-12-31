"""Tickets de soporte: cualquier usuario reporta un problema o pide una mejora; quien tiene el permiso
`desarrollador.gestionar` los atiende, cambia su estado y responde."""

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.core.tiempo import ahora
from app.models.base import BigIntPK, TimestampMixin

CATEGORIAS = ("ERROR", "MEJORA", "CONSULTA", "OTRO")
PRIORIDADES = ("BAJA", "MEDIA", "ALTA", "URGENTE")
ESTADOS = ("ABIERTO", "EN_PROGRESO", "RESUELTO", "CERRADO")


class TicketSoporte(TimestampMixin, Base):
    __tablename__ = "tickets_soporte"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id"), index=True, nullable=False)
    sucursal_id: Mapped[int | None] = mapped_column(ForeignKey("sucursales.id"))
    titulo: Mapped[str] = mapped_column(String(150), nullable=False)
    descripcion: Mapped[str] = mapped_column(Text, nullable=False)
    categoria: Mapped[str] = mapped_column(String(10), default="ERROR", nullable=False)
    prioridad: Mapped[str] = mapped_column(String(10), default="MEDIA", nullable=False)
    estado: Mapped[str] = mapped_column(String(12), default="ABIERTO", index=True, nullable=False)
    pagina: Mapped[str | None] = mapped_column(String(200))  # pantalla desde la que se reportó
    cerrado_en: Mapped[datetime | None] = mapped_column(DateTime)

    usuario = relationship("Usuario", lazy="joined")
    sucursal = relationship("Sucursal", lazy="joined")
    respuestas: Mapped[list["TicketRespuesta"]] = relationship(
        back_populates="ticket", order_by="TicketRespuesta.id", cascade="all, delete-orphan")
    adjuntos: Mapped[list["TicketAdjunto"]] = relationship(
        primaryjoin="and_(TicketAdjunto.ticket_id == TicketSoporte.id, TicketAdjunto.respuesta_id.is_(None))",
        viewonly=True, order_by="TicketAdjunto.id")


class TicketRespuesta(Base):
    __tablename__ = "ticket_respuestas"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets_soporte.id", ondelete="CASCADE"), index=True, nullable=False)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id"), nullable=False)
    mensaje: Mapped[str] = mapped_column(Text, nullable=False)
    de_soporte: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    creado_en: Mapped[datetime] = mapped_column(DateTime, default=ahora, nullable=False)

    ticket: Mapped[TicketSoporte] = relationship(back_populates="respuestas")
    usuario = relationship("Usuario", lazy="joined")
    adjuntos: Mapped[list["TicketAdjunto"]] = relationship(order_by="TicketAdjunto.id")


class TicketAdjunto(Base):
    __tablename__ = "ticket_adjuntos"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets_soporte.id", ondelete="CASCADE"), index=True, nullable=False)
    respuesta_id: Mapped[int | None] = mapped_column(ForeignKey("ticket_respuestas.id", ondelete="CASCADE"))
    archivo: Mapped[str] = mapped_column(String(60), unique=True, nullable=False)
    creado_en: Mapped[datetime] = mapped_column(DateTime, default=ahora, nullable=False)
