"""Fase 4: inventario de artículos en venta, ventas (POS), compras directas, apartados y gastos."""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.core.tiempo import ahora
from app.models.base import TimestampMixin

DINERO = Numeric(12, 2)


class ProductoInventario(TimestampMixin, Base):
    """Artículo único disponible para la venta (cada pieza tiene su propio registro)."""

    __tablename__ = "inventario"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    codigo: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    sucursal_id: Mapped[int] = mapped_column(ForeignKey("sucursales.id"), index=True, nullable=False)
    categoria_id: Mapped[int] = mapped_column(ForeignKey("categorias.id"), nullable=False)
    descripcion: Mapped[str] = mapped_column(String(250), nullable=False)
    marca: Mapped[str | None] = mapped_column(String(80))
    modelo: Mapped[str | None] = mapped_column(String(80))
    tipo_identificador: Mapped[str | None] = mapped_column(String(10))  # SERIE | IMEI | PLACA
    serie: Mapped[str | None] = mapped_column(String(80), index=True)  # valor del identificador
    color: Mapped[str | None] = mapped_column(String(40))
    estado_conservacion: Mapped[str] = mapped_column(String(20), nullable=False)
    accesorios: Mapped[str | None] = mapped_column(String(250))
    observaciones: Mapped[str | None] = mapped_column(String(500))
    ubicacion: Mapped[str | None] = mapped_column(String(60))  # vitrina, estante, almacén…

    # REMATE (empeño no recuperado) | COMPRA (compra directa) | OTRO
    origen: Mapped[str] = mapped_column(String(10), nullable=False)
    articulo_empeno_id: Mapped[int | None] = mapped_column(ForeignKey("empeno_articulos.id"), unique=True)
    compra_id: Mapped[int | None] = mapped_column(ForeignKey("compras.id"), index=True)

    costo: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    precio_venta: Mapped[Decimal | None] = mapped_column(DINERO)
    precio_minimo: Mapped[Decimal | None] = mapped_column(DINERO)  # por debajo requiere autorización
    # POR_PRECIAR | DISPONIBLE | APARTADO | VENDIDO | BAJA
    estado: Mapped[str] = mapped_column(String(12), index=True, default="POR_PRECIAR", nullable=False)
    fecha_ingreso: Mapped[datetime] = mapped_column(DateTime, default=ahora, nullable=False)
    motivo_baja: Mapped[str | None] = mapped_column(String(300))

    categoria: Mapped["Categoria"] = relationship(lazy="joined")  # noqa: F821
    fotos: Mapped[list["InventarioFoto"]] = relationship(
        back_populates="producto", cascade="all, delete-orphan", lazy="selectin"
    )


class InventarioFoto(Base):
    __tablename__ = "inventario_fotos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    producto_id: Mapped[int] = mapped_column(ForeignKey("inventario.id", ondelete="CASCADE"), index=True, nullable=False)
    carpeta: Mapped[str] = mapped_column(String(20), nullable=False)  # "inventario" o "articulos" (heredada del empeño)
    archivo: Mapped[str] = mapped_column(String(255), nullable=False)

    producto: Mapped[ProductoInventario] = relationship(back_populates="fotos")


class Compra(TimestampMixin, Base):
    """Compra directa de artículos a un cliente (sin empeño)."""

    __tablename__ = "compras"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    codigo: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    sucursal_id: Mapped[int] = mapped_column(ForeignKey("sucursales.id"), index=True, nullable=False)
    cliente_id: Mapped[int] = mapped_column(ForeignKey("clientes.id"), index=True, nullable=False)  # vendedor
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id"), nullable=False)
    sesion_caja_id: Mapped[int] = mapped_column(ForeignKey("caja_sesiones.id"), nullable=False)
    fecha: Mapped[datetime] = mapped_column(DateTime, default=ahora, nullable=False)
    total: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    metodo_pago: Mapped[str] = mapped_column(String(20), nullable=False)
    referencia: Mapped[str | None] = mapped_column(String(60))
    observaciones: Mapped[str | None] = mapped_column(Text)
    estado: Mapped[str] = mapped_column(String(10), default="REGISTRADA", nullable=False)  # REGISTRADA | ANULADA
    motivo_anulacion: Mapped[str | None] = mapped_column(String(300))

    cliente: Mapped["Cliente"] = relationship(lazy="joined")  # noqa: F821
    usuario: Mapped["Usuario"] = relationship(lazy="joined")  # noqa: F821
    productos: Mapped[list[ProductoInventario]] = relationship(lazy="selectin", order_by=ProductoInventario.id)


class Venta(TimestampMixin, Base):
    __tablename__ = "ventas"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    codigo: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    sucursal_id: Mapped[int] = mapped_column(ForeignKey("sucursales.id"), index=True, nullable=False)
    cliente_id: Mapped[int | None] = mapped_column(ForeignKey("clientes.id"), index=True)  # NULL = cliente varios
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id"), nullable=False)
    sesion_caja_id: Mapped[int | None] = mapped_column(ForeignKey("caja_sesiones.id"))
    apartado_id: Mapped[int | None] = mapped_column(ForeignKey("apartados.id"), unique=True)
    fecha: Mapped[datetime] = mapped_column(DateTime, default=ahora, index=True, nullable=False)
    subtotal: Mapped[Decimal] = mapped_column(DINERO, nullable=False)  # suma de precios de lista
    descuento: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    total: Mapped[Decimal] = mapped_column(DINERO, nullable=False)  # incluye IGV
    igv: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    # Cómo se afectó al IGV al momento de la venta (la sucursal puede cambiar después): GRAVADO | EXONERADO
    afectacion_igv: Mapped[str] = mapped_column(String(10), default="GRAVADO", nullable=False)
    costo_total: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    metodo_pago: Mapped[str | None] = mapped_column(String(20))
    referencia: Mapped[str | None] = mapped_column(String(60))
    autorizado_por_id: Mapped[int | None] = mapped_column(ForeignKey("usuarios.id"))
    estado: Mapped[str] = mapped_column(String(10), default="COMPLETADA", nullable=False)  # COMPLETADA | ANULADA
    motivo_anulacion: Mapped[str | None] = mapped_column(String(300))

    cliente: Mapped["Cliente | None"] = relationship(lazy="joined")  # noqa: F821
    usuario: Mapped["Usuario"] = relationship(foreign_keys=[usuario_id], lazy="joined")  # noqa: F821
    autorizado_por: Mapped["Usuario | None"] = relationship(foreign_keys=[autorizado_por_id], lazy="joined")  # noqa: F821
    detalles: Mapped[list["VentaDetalle"]] = relationship(
        back_populates="venta", cascade="all, delete-orphan", lazy="selectin"
    )
    comprobantes: Mapped[list["Comprobante"]] = relationship(  # noqa: F821
        lazy="selectin", order_by="Comprobante.id"
    )

    @property
    def comprobante(self):
        """El comprobante vigente o, si no hay, el último emitido."""
        from app.models.notificacion import ESTADOS_VIGENTES

        propios = [c for c in self.comprobantes if c.tipo != "NOTA_CREDITO"]
        vigentes = [c for c in propios if c.estado in ESTADOS_VIGENTES]
        return (vigentes or propios or [None])[-1]


class VentaDetalle(Base):
    __tablename__ = "venta_detalles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    venta_id: Mapped[int] = mapped_column(ForeignKey("ventas.id", ondelete="CASCADE"), index=True, nullable=False)
    producto_id: Mapped[int] = mapped_column(ForeignKey("inventario.id"), nullable=False)
    descripcion: Mapped[str] = mapped_column(String(250), nullable=False)
    precio_lista: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    precio: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    costo: Mapped[Decimal] = mapped_column(DINERO, nullable=False)

    venta: Mapped[Venta] = relationship(back_populates="detalles")
    producto: Mapped[ProductoInventario] = relationship(lazy="joined")


class Apartado(TimestampMixin, Base):
    """Separación de artículos con pagos parciales (venta en abonos)."""

    __tablename__ = "apartados"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    codigo: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    sucursal_id: Mapped[int] = mapped_column(ForeignKey("sucursales.id"), index=True, nullable=False)
    cliente_id: Mapped[int] = mapped_column(ForeignKey("clientes.id"), index=True, nullable=False)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id"), nullable=False)
    fecha: Mapped[datetime] = mapped_column(DateTime, default=ahora, nullable=False)
    fecha_limite: Mapped[date] = mapped_column(Date, nullable=False)
    total: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    pagado: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    # VIGENTE | COMPLETADO | CANCELADO
    estado: Mapped[str] = mapped_column(String(12), index=True, default="VIGENTE", nullable=False)
    penalidad: Mapped[Decimal] = mapped_column(DINERO, default=Decimal("0"), nullable=False)
    devuelto: Mapped[Decimal] = mapped_column(DINERO, default=Decimal("0"), nullable=False)
    motivo_cancelacion: Mapped[str | None] = mapped_column(String(300))
    fecha_cierre: Mapped[datetime | None] = mapped_column(DateTime)
    # GRAVADO | EXONERADO, elegido al apartar; sin valor (apartados antiguos) se usa el de la sede al completarlo
    afectacion_igv: Mapped[str | None] = mapped_column(String(10))

    cliente: Mapped["Cliente"] = relationship(lazy="joined")  # noqa: F821
    usuario: Mapped["Usuario"] = relationship(lazy="joined")  # noqa: F821
    detalles: Mapped[list["ApartadoDetalle"]] = relationship(
        back_populates="apartado", cascade="all, delete-orphan", lazy="selectin"
    )
    pagos: Mapped[list["ApartadoPago"]] = relationship(
        back_populates="apartado", lazy="selectin", order_by="ApartadoPago.id"
    )

    @property
    def saldo(self) -> Decimal:
        return self.total - self.pagado


class ApartadoDetalle(Base):
    __tablename__ = "apartado_detalles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    apartado_id: Mapped[int] = mapped_column(ForeignKey("apartados.id", ondelete="CASCADE"), index=True, nullable=False)
    producto_id: Mapped[int] = mapped_column(ForeignKey("inventario.id"), nullable=False)
    descripcion: Mapped[str] = mapped_column(String(250), nullable=False)
    precio_lista: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    precio: Mapped[Decimal] = mapped_column(DINERO, nullable=False)

    apartado: Mapped[Apartado] = relationship(back_populates="detalles")
    producto: Mapped[ProductoInventario] = relationship(lazy="joined")


class ApartadoPago(Base):
    __tablename__ = "apartado_pagos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    codigo: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    apartado_id: Mapped[int] = mapped_column(ForeignKey("apartados.id"), index=True, nullable=False)
    sesion_caja_id: Mapped[int] = mapped_column(ForeignKey("caja_sesiones.id"), nullable=False)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id"), nullable=False)
    fecha: Mapped[datetime] = mapped_column(DateTime, default=ahora, nullable=False)
    monto: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    saldo_despues: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    metodo_pago: Mapped[str] = mapped_column(String(20), nullable=False)
    referencia: Mapped[str | None] = mapped_column(String(60))

    apartado: Mapped[Apartado] = relationship(back_populates="pagos")
    usuario: Mapped["Usuario"] = relationship(lazy="joined")  # noqa: F821


class Gasto(TimestampMixin, Base):
    __tablename__ = "gastos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    codigo: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    sucursal_id: Mapped[int] = mapped_column(ForeignKey("sucursales.id"), index=True, nullable=False)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id"), nullable=False)
    fecha: Mapped[date] = mapped_column(Date, index=True, nullable=False)
    categoria: Mapped[str] = mapped_column(String(30), index=True, nullable=False)
    descripcion: Mapped[str] = mapped_column(String(250), nullable=False)
    monto: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    metodo_pago: Mapped[str] = mapped_column(String(20), nullable=False)
    referencia: Mapped[str | None] = mapped_column(String(60))
    comprobante: Mapped[str | None] = mapped_column(String(60))  # p. ej. "Factura F001-123"
    proveedor: Mapped[str | None] = mapped_column(String(150))
    desde_caja: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sesion_caja_id: Mapped[int | None] = mapped_column(ForeignKey("caja_sesiones.id"))
    anulado: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    motivo_anulacion: Mapped[str | None] = mapped_column(String(300))

    usuario: Mapped["Usuario"] = relationship(lazy="joined")  # noqa: F821
