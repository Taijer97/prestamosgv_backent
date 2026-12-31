from sqlalchemy import JSON, Boolean, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.base import TimestampMixin


class Empresa(TimestampMixin, Base):
    """Datos de la empresa (una sola fila, id = 1)."""

    __tablename__ = "empresa"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ruc: Mapped[str | None] = mapped_column(String(11))
    razon_social: Mapped[str] = mapped_column(String(200), nullable=False)
    nombre_comercial: Mapped[str] = mapped_column(String(200), nullable=False)
    direccion: Mapped[str | None] = mapped_column(String(250))
    telefono: Mapped[str | None] = mapped_column(String(20))
    email: Mapped[str | None] = mapped_column(String(120))
    web: Mapped[str | None] = mapped_column(String(120))


class Sucursal(TimestampMixin, Base):
    __tablename__ = "sucursales"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    codigo: Mapped[str] = mapped_column(String(10), unique=True, nullable=False)
    nombre: Mapped[str] = mapped_column(String(100), nullable=False)
    direccion: Mapped[str | None] = mapped_column(String(250))
    distrito: Mapped[str | None] = mapped_column(String(80))
    provincia: Mapped[str | None] = mapped_column(String(80))
    departamento: Mapped[str | None] = mapped_column(String(80))
    telefono: Mapped[str | None] = mapped_column(String(20))
    email: Mapped[str | None] = mapped_column(String(120))
    activa: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Series de comprobantes electrónicos de este local (si están vacías se usan las de Configuración)
    serie_boleta: Mapped[str | None] = mapped_column(String(4))
    serie_factura: Mapped[str | None] = mapped_column(String(4))
    # Código de establecimiento anexo registrado en SUNAT (0000 = domicilio fiscal)
    codigo_sunat: Mapped[str] = mapped_column(String(4), default="0000", server_default="0000", nullable=False)
    # IGV: los locales en la Amazonía (Ley 27037) pueden vender exonerados del IGV
    exonerada_igv: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    leyenda_exoneracion: Mapped[str | None] = mapped_column(String(200))


class Parametro(TimestampMixin, Base):
    """Parámetros configurables del sistema (clave/valor tipado)."""

    __tablename__ = "parametros"

    clave: Mapped[str] = mapped_column(String(60), primary_key=True)
    valor: Mapped[str] = mapped_column(Text, nullable=False)
    tipo: Mapped[str] = mapped_column(String(20), nullable=False)  # texto|entero|decimal|booleano
    grupo: Mapped[str] = mapped_column(String(40), nullable=False)
    descripcion: Mapped[str] = mapped_column(String(200), nullable=False)
    opciones: Mapped[str | None] = mapped_column(String(200))  # valores permitidos, separados por coma


class AjustesDesarrollo(TimestampMixin, Base):
    """Ajustes del apartado Desarrollador (una sola fila, id = 1): apartados habilitados, marcadores y aviso global.

    `apartados`: {clave: {"habilitado": bool, "marcador": NUEVO | DESARROLLO | BETA | MANTENIMIENTO | None}}.
    Las claves las define el frontend (rutas del menú y apartados de Configuración); las que no figuran están
    habilitadas y sin marcador.
    """

    __tablename__ = "ajustes_desarrollo"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    apartados: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    aviso_activo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    aviso_texto: Mapped[str | None] = mapped_column(String(300))
    aviso_nivel: Mapped[str] = mapped_column(String(10), default="info", nullable=False)  # info | alerta | peligro
