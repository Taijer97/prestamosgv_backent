"""Fase 5: recordatorios por WhatsApp y comprobantes electrónicos."""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import JSON, Boolean, Date, DateTime, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.core.tiempo import ahora
from app.models.base import BigIntPK, TimestampMixin

DINERO = Numeric(12, 2)


class PlantillaMensaje(TimestampMixin, Base):
    """Texto de cada tipo de recordatorio. Variables: {cliente} {codigo} {fecha} {monto} {empresa} {telefono}."""

    __tablename__ = "plantillas_mensaje"

    tipo: Mapped[str] = mapped_column(String(30), primary_key=True)
    nombre: Mapped[str] = mapped_column(String(80), nullable=False)
    texto: Mapped[str] = mapped_column(Text, nullable=False)
    activa: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Para la API oficial de WhatsApp: nombre de la plantilla aprobada por Meta y su idioma
    plantilla_meta: Mapped[str | None] = mapped_column(String(80))
    idioma_meta: Mapped[str] = mapped_column(String(10), default="es", nullable=False)


class Notificacion(Base):
    __tablename__ = "notificaciones"
    __table_args__ = (UniqueConstraint("tipo", "entidad", "entidad_id", "clave", name="uq_notificacion_evento"),)

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    tipo: Mapped[str] = mapped_column(String(30), index=True, nullable=False)
    entidad: Mapped[str] = mapped_column(String(20), nullable=False)  # empenos | prestamos | apartados
    entidad_id: Mapped[int] = mapped_column(Integer, nullable=False)
    clave: Mapped[str] = mapped_column(String(40), nullable=False)  # evita duplicados (p. ej. fecha de vencimiento)
    sucursal_id: Mapped[int] = mapped_column(ForeignKey("sucursales.id"), index=True, nullable=False)
    cliente_id: Mapped[int] = mapped_column(ForeignKey("clientes.id"), index=True, nullable=False)
    telefono: Mapped[str | None] = mapped_column(String(20))
    mensaje: Mapped[str] = mapped_column(Text, nullable=False)
    variables: Mapped[dict] = mapped_column(JSON, nullable=False)
    # PENDIENTE | ENVIADO | ERROR | OMITIDO
    estado: Mapped[str] = mapped_column(String(10), index=True, default="PENDIENTE", nullable=False)
    canal: Mapped[str | None] = mapped_column(String(10))  # ENLACE | API
    creado_en: Mapped[datetime] = mapped_column(DateTime, default=ahora, index=True, nullable=False)
    enviado_en: Mapped[datetime | None] = mapped_column(DateTime)
    enviado_por_id: Mapped[int | None] = mapped_column(ForeignKey("usuarios.id"))
    intentos: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error: Mapped[str | None] = mapped_column(String(500))
    id_externo: Mapped[str | None] = mapped_column(String(120))

    cliente: Mapped["Cliente"] = relationship(lazy="joined")  # noqa: F821


class Comprobante(TimestampMixin, Base):
    """Boleta o factura electrónica emitida a través del proveedor (OSE/PSE)."""

    __tablename__ = "comprobantes"
    __table_args__ = (UniqueConstraint("serie", "numero", name="uq_comprobante_serie_numero"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tipo: Mapped[str] = mapped_column(String(10), nullable=False)  # BOLETA | FACTURA
    serie: Mapped[str] = mapped_column(String(4), nullable=False)
    numero: Mapped[int] = mapped_column(Integer, nullable=False)
    venta_id: Mapped[int] = mapped_column(ForeignKey("ventas.id"), index=True, nullable=False)
    sucursal_id: Mapped[int] = mapped_column(ForeignKey("sucursales.id"), nullable=False)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id"), nullable=False)
    fecha_emision: Mapped[date] = mapped_column(Date, nullable=False)
    cliente_tipo_documento: Mapped[str] = mapped_column(String(10), nullable=False)
    cliente_numero_documento: Mapped[str] = mapped_column(String(15), nullable=False)
    cliente_nombre: Mapped[str] = mapped_column(String(200), nullable=False)
    cliente_direccion: Mapped[str | None] = mapped_column(String(250))
    gravada: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    exonerada: Mapped[Decimal] = mapped_column(DINERO, default=0, nullable=False)
    igv: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    total: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    # PENDIENTE | ACEPTADO | RECHAZADO | ERROR | ANULADO
    estado: Mapped[str] = mapped_column(String(10), index=True, default="PENDIENTE", nullable=False)
    proveedor: Mapped[str] = mapped_column(String(20), nullable=False)
    descripcion_sunat: Mapped[str | None] = mapped_column(String(500))
    enlace_pdf: Mapped[str | None] = mapped_column(String(300))
    enlace_xml: Mapped[str | None] = mapped_column(String(300))
    codigo_hash: Mapped[str | None] = mapped_column(String(120))
    cadena_qr: Mapped[str | None] = mapped_column(String(500))
    respuesta: Mapped[dict | None] = mapped_column(JSON)
    intentos: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    motivo_anulacion: Mapped[str | None] = mapped_column(String(300))

    @property
    def numero_completo(self) -> str:
        return f"{self.serie}-{self.numero:08d}"
