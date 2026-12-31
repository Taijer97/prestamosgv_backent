"""Fase 5: recordatorios por WhatsApp y comprobantes electrónicos."""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (JSON, Boolean, Date, DateTime, ForeignKey, Integer, LargeBinary, Numeric, String, Text,
                        UniqueConstraint)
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


# Estados en los que el comprobante sigue valiendo ante SUNAT (la venta no se puede anular)
ESTADOS_VIGENTES = ("PENDIENTE", "ACEPTADO", "ANULANDO")
BINARIO = LargeBinary(length=16 * 1024 * 1024)  # MEDIUMBLOB en MySQL


class Comprobante(TimestampMixin, Base):
    """Boleta, factura o nota de crédito electrónica emitida directamente a SUNAT (SEE - Del Contribuyente)."""

    __tablename__ = "comprobantes"
    __table_args__ = (UniqueConstraint("serie", "numero", name="uq_comprobante_serie_numero"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tipo: Mapped[str] = mapped_column(String(15), nullable=False)  # BOLETA | FACTURA | NOTA_CREDITO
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
    # PENDIENTE (recibido, sin CDR) | ACEPTADO | RECHAZADO | ERROR (no llegó a SUNAT) | ANULANDO (baja en
    # proceso) | ANULADO
    estado: Mapped[str] = mapped_column(String(10), index=True, default="PENDIENTE", nullable=False)
    proveedor: Mapped[str] = mapped_column(String(20), nullable=False)  # SUNAT (los antiguos: NUBEFACT)
    descripcion_sunat: Mapped[str | None] = mapped_column(String(500))
    # Enlaces del proveedor anterior (Nubefact): solo para comprobantes antiguos
    enlace_pdf: Mapped[str | None] = mapped_column(String(300))
    enlace_xml: Mapped[str | None] = mapped_column(String(300))
    codigo_hash: Mapped[str | None] = mapped_column(String(120))
    cadena_qr: Mapped[str | None] = mapped_column(String(500))
    respuesta: Mapped[dict | None] = mapped_column(JSON)
    intentos: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    motivo_anulacion: Mapped[str | None] = mapped_column(String(300))
    # Nota de crédito: comprobante al que modifica y motivo (catálogo 09 de SUNAT)
    comprobante_ref_id: Mapped[int | None] = mapped_column(ForeignKey("comprobantes.id"))
    motivo_codigo: Mapped[str | None] = mapped_column(String(2))
    xml: Mapped[bytes | None] = mapped_column(BINARIO, deferred=True)  # XML firmado enviado
    cdr: Mapped[bytes | None] = mapped_column(BINARIO, deferred=True)  # constancia de recepción (zip)
    # Baja: comunicación de baja (RA-...) o resumen diario (RC-...) y el ticket que devuelve SUNAT
    resumen_id: Mapped[str | None] = mapped_column(String(30))
    ticket: Mapped[str | None] = mapped_column(String(40))

    referencia: Mapped["Comprobante | None"] = relationship(remote_side=[id], lazy="joined")

    @property
    def numero_completo(self) -> str:
        return f"{self.serie}-{self.numero:08d}"

    @property
    def referencia_numero(self) -> str | None:
        return self.referencia.numero_completo if self.referencia else None

    @property
    def tiene_xml(self) -> bool:
        return self.proveedor == "SUNAT" and self.codigo_hash is not None


class ConfiguracionSunat(TimestampMixin, Base):
    """Credenciales para emitir directo a SUNAT (una sola fila, id = 1). Los secretos se guardan cifrados."""

    __tablename__ = "configuracion_sunat"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    modo: Mapped[str] = mapped_column(String(10), default="BETA", nullable=False)  # BETA | PRODUCCION
    usuario_sol: Mapped[str | None] = mapped_column(String(30))  # usuario secundario, sin el RUC
    clave_sol: Mapped[bytes | None] = mapped_column(LargeBinary)
    certificado: Mapped[bytes | None] = mapped_column(LargeBinary(length=1024 * 1024))  # .pfx cifrado
    clave_certificado: Mapped[bytes | None] = mapped_column(LargeBinary)
    certificado_titular: Mapped[str | None] = mapped_column(String(250))
    certificado_vence: Mapped[datetime | None] = mapped_column(DateTime)
    certificado_prueba: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
