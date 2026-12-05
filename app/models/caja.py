from datetime import datetime
from decimal import Decimal

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.core.tiempo import ahora
from app.models.base import BigIntPK, TimestampMixin

DINERO = Numeric(12, 2)


class MetodoPago(Base):
    __tablename__ = "metodos_pago"

    codigo: Mapped[str] = mapped_column(String(20), primary_key=True)
    nombre: Mapped[str] = mapped_column(String(50), nullable=False)
    es_efectivo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    requiere_referencia: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    activo: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    orden: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class CajaSesion(TimestampMixin, Base):
    """Turno de caja de un usuario: apertura, movimientos y cierre con arqueo."""

    __tablename__ = "caja_sesiones"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sucursal_id: Mapped[int] = mapped_column(ForeignKey("sucursales.id"), index=True, nullable=False)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id"), index=True, nullable=False)
    estado: Mapped[str] = mapped_column(String(10), default="ABIERTA", index=True, nullable=False)

    fecha_apertura: Mapped[datetime] = mapped_column(DateTime, default=ahora, nullable=False)
    monto_apertura: Mapped[Decimal] = mapped_column(DINERO, nullable=False)

    fecha_cierre: Mapped[datetime | None] = mapped_column(DateTime)
    efectivo_esperado: Mapped[Decimal | None] = mapped_column(DINERO)
    efectivo_contado: Mapped[Decimal | None] = mapped_column(DINERO)
    diferencia: Mapped[Decimal | None] = mapped_column(DINERO)
    detalle_arqueo: Mapped[dict | None] = mapped_column(JSON)  # {"200": 2, "0.50": 4, ...}
    resumen_cierre: Mapped[dict | None] = mapped_column(JSON)  # totales por método al cerrar
    # Cuadre de los medios distintos al efectivo: {"YAPE": {"nombre", "esperado", "contado", "diferencia",
    #   "verificados": [ids de movimientos marcados]}, ...}
    arqueo_metodos: Mapped[dict | None] = mapped_column(JSON)
    diferencia_total: Mapped[Decimal | None] = mapped_column(DINERO)  # efectivo + demás medios
    observaciones_cierre: Mapped[str | None] = mapped_column(String(500))

    usuario: Mapped["Usuario"] = relationship(lazy="joined")  # noqa: F821
    sucursal: Mapped["Sucursal"] = relationship(lazy="joined")  # noqa: F821
    movimientos: Mapped[list["CajaMovimiento"]] = relationship(
        back_populates="sesion", lazy="selectin", order_by="CajaMovimiento.id"
    )


class CajaMovimiento(Base):
    __tablename__ = "caja_movimientos"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    sesion_id: Mapped[int] = mapped_column(ForeignKey("caja_sesiones.id"), index=True, nullable=False)
    fecha: Mapped[datetime] = mapped_column(DateTime, default=ahora, nullable=False)
    tipo: Mapped[str] = mapped_column(String(10), nullable=False)  # INGRESO | EGRESO
    # DESEMBOLSO_EMPENO | PAGO_EMPENO | ANULACION_EMPENO | INGRESO_MANUAL | EGRESO_MANUAL
    concepto: Mapped[str] = mapped_column(String(30), index=True, nullable=False)
    descripcion: Mapped[str] = mapped_column(String(250), nullable=False)
    monto: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    metodo_pago: Mapped[str] = mapped_column(ForeignKey("metodos_pago.codigo"), nullable=False)
    referencia: Mapped[str | None] = mapped_column(String(60))
    empeno_id: Mapped[int | None] = mapped_column(ForeignKey("empenos.id"), index=True)
    pago_empeno_id: Mapped[int | None] = mapped_column(ForeignKey("empeno_pagos.id"))
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id"), nullable=False)

    sesion: Mapped[CajaSesion] = relationship(back_populates="movimientos")
