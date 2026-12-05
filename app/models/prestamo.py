from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import JSON, Boolean, Date, DateTime, ForeignKey, Integer, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.core.tiempo import ahora
from app.models.base import TimestampMixin

DINERO = Numeric(12, 2)
TASA = Numeric(7, 3)


class ProductoPrestamo(TimestampMixin, Base):
    """Tipo de préstamo con sus condiciones por defecto (p. ej. Personal, Comercial)."""

    __tablename__ = "productos_prestamo"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    nombre: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    descripcion: Mapped[str | None] = mapped_column(String(250))
    tasa_interes_mensual: Mapped[Decimal] = mapped_column(TASA, nullable=False)
    metodo_calculo: Mapped[str] = mapped_column(String(10), nullable=False)  # FRANCES | FLAT
    tasa_mora_diaria: Mapped[Decimal] = mapped_column(TASA, nullable=False)  # % diario sobre lo vencido
    dias_gracia_mora: Mapped[int] = mapped_column(Integer, nullable=False)
    monto_minimo: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    monto_maximo: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    cuotas_maximas: Mapped[int] = mapped_column(Integer, nullable=False)
    frecuencias: Mapped[str] = mapped_column(String(60), nullable=False)  # "SEMANAL,QUINCENAL,MENSUAL"
    requiere_aval: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    activo: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class Prestamo(TimestampMixin, Base):
    __tablename__ = "prestamos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    codigo: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    sucursal_id: Mapped[int] = mapped_column(ForeignKey("sucursales.id"), index=True, nullable=False)
    cliente_id: Mapped[int] = mapped_column(ForeignKey("clientes.id"), index=True, nullable=False)
    producto_id: Mapped[int] = mapped_column(ForeignKey("productos_prestamo.id"), nullable=False)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id"), nullable=False)  # quien registró
    fecha_solicitud: Mapped[datetime] = mapped_column(DateTime, default=ahora, nullable=False)

    monto: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    tasa_interes_mensual: Mapped[Decimal] = mapped_column(TASA, nullable=False)
    metodo_calculo: Mapped[str] = mapped_column(String(10), nullable=False)
    frecuencia: Mapped[str] = mapped_column(String(10), nullable=False)  # SEMANAL|QUINCENAL|MENSUAL
    numero_cuotas: Mapped[int] = mapped_column(Integer, nullable=False)
    tasa_mora_diaria: Mapped[Decimal] = mapped_column(TASA, nullable=False)
    dias_gracia_mora: Mapped[int] = mapped_column(Integer, nullable=False)
    cuota_referencial: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    total_intereses: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    proposito: Mapped[str | None] = mapped_column(String(250))

    # Garantía: SIN_GARANTIA | AVAL | GARANTIA
    tipo_garantia: Mapped[str] = mapped_column(String(15), nullable=False)
    descripcion_garantia: Mapped[str | None] = mapped_column(String(500))
    valor_garantia: Mapped[Decimal | None] = mapped_column(DINERO)

    # Evaluación
    ingreso_mensual: Mapped[Decimal | None] = mapped_column(DINERO)
    gastos_mensuales: Mapped[Decimal | None] = mapped_column(DINERO)
    observaciones_evaluacion: Mapped[str | None] = mapped_column(Text)

    # SOLICITADO | APROBADO | RECHAZADO | VIGENTE | CANCELADO | ANULADO
    estado: Mapped[str] = mapped_column(String(12), index=True, default="SOLICITADO", nullable=False)
    aprobado_por_id: Mapped[int | None] = mapped_column(ForeignKey("usuarios.id"))
    fecha_aprobacion: Mapped[datetime | None] = mapped_column(DateTime)
    motivo_rechazo: Mapped[str | None] = mapped_column(String(300))
    fecha_desembolso: Mapped[date | None] = mapped_column(Date)
    desembolsado_por_id: Mapped[int | None] = mapped_column(ForeignKey("usuarios.id"))
    metodo_desembolso: Mapped[str | None] = mapped_column(String(20))
    saldo_capital: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    fecha_cierre: Mapped[datetime | None] = mapped_column(DateTime)
    motivo_anulacion: Mapped[str | None] = mapped_column(String(300))

    cliente: Mapped["Cliente"] = relationship(lazy="joined")  # noqa: F821
    producto: Mapped[ProductoPrestamo] = relationship(lazy="joined")
    sucursal: Mapped["Sucursal"] = relationship(lazy="joined")  # noqa: F821
    usuario: Mapped["Usuario"] = relationship(foreign_keys=[usuario_id], lazy="joined")  # noqa: F821
    aprobado_por: Mapped["Usuario | None"] = relationship(foreign_keys=[aprobado_por_id], lazy="joined")  # noqa: F821
    avales: Mapped[list["AvalPrestamo"]] = relationship(
        back_populates="prestamo", cascade="all, delete-orphan", lazy="selectin"
    )
    cuotas: Mapped[list["CuotaPrestamo"]] = relationship(
        back_populates="prestamo", cascade="all, delete-orphan", lazy="selectin", order_by="CuotaPrestamo.numero"
    )
    pagos: Mapped[list["PagoPrestamo"]] = relationship(
        back_populates="prestamo", lazy="selectin", order_by="PagoPrestamo.id"
    )


class AvalPrestamo(Base):
    __tablename__ = "prestamo_avales"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    prestamo_id: Mapped[int] = mapped_column(ForeignKey("prestamos.id", ondelete="CASCADE"), index=True, nullable=False)
    cliente_id: Mapped[int | None] = mapped_column(ForeignKey("clientes.id"))
    tipo_documento: Mapped[str] = mapped_column(String(10), nullable=False)
    numero_documento: Mapped[str] = mapped_column(String(15), nullable=False)
    nombre: Mapped[str] = mapped_column(String(200), nullable=False)
    telefono: Mapped[str | None] = mapped_column(String(20))
    direccion: Mapped[str | None] = mapped_column(String(250))
    relacion: Mapped[str | None] = mapped_column(String(50))

    prestamo: Mapped[Prestamo] = relationship(back_populates="avales")


class CuotaPrestamo(Base):
    __tablename__ = "prestamo_cuotas"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    prestamo_id: Mapped[int] = mapped_column(ForeignKey("prestamos.id", ondelete="CASCADE"), index=True, nullable=False)
    numero: Mapped[int] = mapped_column(Integer, nullable=False)
    fecha_vencimiento: Mapped[date] = mapped_column(Date, index=True, nullable=False)
    capital: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    interes: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    monto: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    saldo_despues: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    pagado_capital: Mapped[Decimal] = mapped_column(DINERO, default=Decimal("0"), nullable=False)
    pagado_interes: Mapped[Decimal] = mapped_column(DINERO, default=Decimal("0"), nullable=False)
    pagado_mora: Mapped[Decimal] = mapped_column(DINERO, default=Decimal("0"), nullable=False)
    mora_condonada: Mapped[Decimal] = mapped_column(DINERO, default=Decimal("0"), nullable=False)
    interes_condonado: Mapped[Decimal] = mapped_column(DINERO, default=Decimal("0"), nullable=False)
    estado: Mapped[str] = mapped_column(String(10), default="PENDIENTE", nullable=False)  # PENDIENTE|PARCIAL|PAGADA
    fecha_pago: Mapped[date | None] = mapped_column(Date)

    prestamo: Mapped[Prestamo] = relationship(back_populates="cuotas")


class PagoPrestamo(Base):
    __tablename__ = "prestamo_pagos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    codigo: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    prestamo_id: Mapped[int] = mapped_column(ForeignKey("prestamos.id"), index=True, nullable=False)
    sesion_caja_id: Mapped[int] = mapped_column(ForeignKey("caja_sesiones.id"), nullable=False)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id"), nullable=False)
    fecha: Mapped[datetime] = mapped_column(DateTime, default=ahora, nullable=False)
    tipo: Mapped[str] = mapped_column(String(12), nullable=False)  # CUOTA | CANCELACION
    total: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    aplicado_mora: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    aplicado_interes: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    aplicado_capital: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    descuento_mora: Mapped[Decimal] = mapped_column(DINERO, default=Decimal("0"), nullable=False)
    interes_no_devengado: Mapped[Decimal] = mapped_column(DINERO, default=Decimal("0"), nullable=False)
    saldo_capital_despues: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    detalle: Mapped[list] = mapped_column(JSON, nullable=False)  # [{cuota, mora, interes, capital}]
    metodo_pago: Mapped[str] = mapped_column(String(20), nullable=False)
    referencia: Mapped[str | None] = mapped_column(String(60))
    motivo_descuento: Mapped[str | None] = mapped_column(String(250))
    autorizado_por_id: Mapped[int | None] = mapped_column(ForeignKey("usuarios.id"))

    prestamo: Mapped[Prestamo] = relationship(back_populates="pagos")
    usuario: Mapped["Usuario"] = relationship(foreign_keys=[usuario_id], lazy="joined")  # noqa: F821
    autorizado_por: Mapped["Usuario | None"] = relationship(  # noqa: F821
        foreign_keys=[autorizado_por_id], lazy="joined"
    )
