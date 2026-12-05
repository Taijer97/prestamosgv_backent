from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.core.tiempo import ahora
from app.models.base import TimestampMixin

DINERO = Numeric(12, 2)
TASA = Numeric(7, 3)


class Categoria(TimestampMixin, Base):
    """Categoría de artículo: define cuánto se presta y en qué condiciones."""

    __tablename__ = "categorias"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    nombre: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    descripcion: Mapped[str | None] = mapped_column(String(250))
    porcentaje_prestamo: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)  # % del avalúo
    tasa_interes_mensual: Mapped[Decimal] = mapped_column(TASA, nullable=False)  # % mensual
    plazo_dias: Mapped[int] = mapped_column(Integer, nullable=False)
    dias_gracia: Mapped[int] = mapped_column(Integer, nullable=False)
    tasa_mora_diaria: Mapped[Decimal] = mapped_column(TASA, nullable=False)  # % diario sobre capital
    dias_minimos_cobro: Mapped[int] = mapped_column(Integer, nullable=False)
    activo: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class Correlativo(Base):
    """Numeración por sucursal y tipo de documento (empeño, ticket, etc.)."""

    __tablename__ = "correlativos"

    sucursal_id: Mapped[int] = mapped_column(ForeignKey("sucursales.id"), primary_key=True)
    tipo: Mapped[str] = mapped_column(String(20), primary_key=True)
    ultimo: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class Empeno(TimestampMixin, Base):
    __tablename__ = "empenos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    codigo: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    sucursal_id: Mapped[int] = mapped_column(ForeignKey("sucursales.id"), index=True, nullable=False)
    cliente_id: Mapped[int] = mapped_column(ForeignKey("clientes.id"), index=True, nullable=False)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id"), nullable=False)
    categoria_id: Mapped[int] = mapped_column(ForeignKey("categorias.id"), nullable=False)

    fecha: Mapped[datetime] = mapped_column(DateTime, default=ahora, nullable=False)
    # Inicio del periodo actual (se reinicia con cada refrendo/abono) y su vencimiento
    fecha_inicio: Mapped[date] = mapped_column(Date, nullable=False)
    fecha_vencimiento: Mapped[date] = mapped_column(Date, index=True, nullable=False)

    valor_tasacion: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    capital_inicial: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    capital_pendiente: Mapped[Decimal] = mapped_column(DINERO, nullable=False)

    # Condiciones pactadas (copiadas de la categoría al momento del contrato)
    tasa_interes_mensual: Mapped[Decimal] = mapped_column(TASA, nullable=False)
    tasa_mora_diaria: Mapped[Decimal] = mapped_column(TASA, nullable=False)
    plazo_dias: Mapped[int] = mapped_column(Integer, nullable=False)
    dias_gracia: Mapped[int] = mapped_column(Integer, nullable=False)
    dias_minimos_cobro: Mapped[int] = mapped_column(Integer, nullable=False)

    # VIGENTE | VENCIDO (en gracia) | REMATE | DESEMPENADO | ANULADO
    estado: Mapped[str] = mapped_column(String(15), index=True, default="VIGENTE", nullable=False)
    fecha_cierre: Mapped[datetime | None] = mapped_column(DateTime)
    motivo_anulacion: Mapped[str | None] = mapped_column(String(300))
    metodo_desembolso: Mapped[str] = mapped_column(String(20), nullable=False)
    total_refrendos: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    observaciones: Mapped[str | None] = mapped_column(Text)

    cliente: Mapped["Cliente"] = relationship(lazy="joined")  # noqa: F821
    usuario: Mapped["Usuario"] = relationship(lazy="joined")  # noqa: F821
    sucursal: Mapped["Sucursal"] = relationship(lazy="joined")  # noqa: F821
    categoria: Mapped[Categoria] = relationship(lazy="joined")
    articulos: Mapped[list["ArticuloEmpeno"]] = relationship(
        back_populates="empeno", cascade="all, delete-orphan", lazy="selectin", order_by="ArticuloEmpeno.id"
    )
    pagos: Mapped[list["PagoEmpeno"]] = relationship(
        back_populates="empeno", lazy="selectin", order_by="PagoEmpeno.id"
    )
    entrega: Mapped["EntregaEmpeno | None"] = relationship(back_populates="empeno", lazy="selectin", uselist=False)

    @property
    def articulos_texto(self) -> str:
        if not self.articulos:
            return ""
        primero = self.articulos[0].descripcion
        resto = len(self.articulos) - 1
        return f"{primero} (+{resto} más)" if resto else primero


class ArticuloEmpeno(Base):
    __tablename__ = "empeno_articulos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    empeno_id: Mapped[int] = mapped_column(ForeignKey("empenos.id", ondelete="CASCADE"), index=True, nullable=False)
    categoria_id: Mapped[int] = mapped_column(ForeignKey("categorias.id"), nullable=False)
    descripcion: Mapped[str] = mapped_column(String(250), nullable=False)
    marca: Mapped[str | None] = mapped_column(String(80))
    modelo: Mapped[str | None] = mapped_column(String(80))
    tipo_identificador: Mapped[str | None] = mapped_column(String(10))  # SERIE | IMEI | PLACA
    serie: Mapped[str | None] = mapped_column(String(80), index=True)  # valor del identificador
    color: Mapped[str | None] = mapped_column(String(40))
    estado_conservacion: Mapped[str] = mapped_column(String(20), nullable=False)  # NUEVO|BUENO|REGULAR|MALO
    accesorios: Mapped[str | None] = mapped_column(String(250))
    valor_tasacion: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    observaciones: Mapped[str | None] = mapped_column(String(500))
    # EN_CUSTODIA | DEVUELTO | EN_REMATE | VENDIDO
    estado: Mapped[str] = mapped_column(String(15), default="EN_CUSTODIA", nullable=False)

    empeno: Mapped[Empeno] = relationship(back_populates="articulos")
    categoria: Mapped[Categoria] = relationship(lazy="joined")
    fotos: Mapped[list["ArticuloFoto"]] = relationship(
        back_populates="articulo", cascade="all, delete-orphan", lazy="selectin"
    )


class ArticuloFoto(Base):
    __tablename__ = "empeno_articulo_fotos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    articulo_id: Mapped[int] = mapped_column(
        ForeignKey("empeno_articulos.id", ondelete="CASCADE"), index=True, nullable=False
    )
    archivo: Mapped[str] = mapped_column(String(255), nullable=False)
    creado_en: Mapped[datetime] = mapped_column(DateTime, default=ahora, nullable=False)

    articulo: Mapped[ArticuloEmpeno] = relationship(back_populates="fotos")


class PagoEmpeno(Base):
    __tablename__ = "empeno_pagos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    codigo: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    empeno_id: Mapped[int] = mapped_column(ForeignKey("empenos.id"), index=True, nullable=False)
    sesion_caja_id: Mapped[int] = mapped_column(ForeignKey("caja_sesiones.id"), nullable=False)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id"), nullable=False)
    fecha: Mapped[datetime] = mapped_column(DateTime, default=ahora, nullable=False)
    tipo: Mapped[str] = mapped_column(String(15), nullable=False)  # REFRENDO | ABONO | DESEMPENO

    dias_cobrados: Mapped[int] = mapped_column(Integer, nullable=False)
    dias_atraso: Mapped[int] = mapped_column(Integer, nullable=False)
    interes: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    mora: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    descuento: Mapped[Decimal] = mapped_column(DINERO, default=Decimal("0"), nullable=False)
    capital: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    total: Mapped[Decimal] = mapped_column(DINERO, nullable=False)

    capital_antes: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    capital_despues: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    vencimiento_anterior: Mapped[date] = mapped_column(Date, nullable=False)
    vencimiento_nuevo: Mapped[date | None] = mapped_column(Date)

    metodo_pago: Mapped[str] = mapped_column(String(20), nullable=False)
    referencia: Mapped[str | None] = mapped_column(String(60))
    motivo_descuento: Mapped[str | None] = mapped_column(String(250))
    autorizado_por_id: Mapped[int | None] = mapped_column(ForeignKey("usuarios.id"))

    empeno: Mapped[Empeno] = relationship(back_populates="pagos")
    usuario: Mapped["Usuario"] = relationship(foreign_keys=[usuario_id], lazy="joined")  # noqa: F821
    autorizado_por: Mapped["Usuario | None"] = relationship(  # noqa: F821
        foreign_keys=[autorizado_por_id], lazy="joined"
    )


class EntregaEmpeno(Base):
    """Entrega voluntaria (remate anticipado): el cliente deja los bienes para cancelar su deuda antes del remate.

    La deuda (capital + interés + mora a la fecha) queda cancelada con los bienes, que pasan al inventario. Si la casa
    decide entregarle al cliente una diferencia, sale de caja y se registra como gasto.
    """

    __tablename__ = "empeno_entregas"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    empeno_id: Mapped[int] = mapped_column(ForeignKey("empenos.id"), unique=True, nullable=False)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id"), nullable=False)
    autorizado_por_id: Mapped[int | None] = mapped_column(ForeignKey("usuarios.id"))
    fecha: Mapped[datetime] = mapped_column(DateTime, default=ahora, nullable=False)
    motivo: Mapped[str] = mapped_column(String(300), nullable=False)

    capital: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    interes: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    mora: Mapped[Decimal] = mapped_column(DINERO, nullable=False)
    deuda: Mapped[Decimal] = mapped_column(DINERO, nullable=False)  # capital + interés + mora cancelados
    valor_tasacion: Mapped[Decimal] = mapped_column(DINERO, nullable=False)

    # Diferencia que la casa entrega al cliente (0 si no se le da nada); se registra como gasto
    diferencia: Mapped[Decimal] = mapped_column(DINERO, default=Decimal("0"), nullable=False)
    metodo_pago: Mapped[str | None] = mapped_column(String(20))
    referencia: Mapped[str | None] = mapped_column(String(60))
    gasto_id: Mapped[int | None] = mapped_column(ForeignKey("gastos.id"))

    empeno: Mapped[Empeno] = relationship(back_populates="entrega")
    usuario: Mapped["Usuario"] = relationship(foreign_keys=[usuario_id], lazy="joined")  # noqa: F821
    autorizado_por: Mapped["Usuario | None"] = relationship(  # noqa: F821
        foreign_keys=[autorizado_por_id], lazy="joined"
    )
    gasto: Mapped["Gasto | None"] = relationship(lazy="joined")  # noqa: F821
