from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.schemas.auditoria import UsuarioMini
from app.schemas.comun import Esquema, Ref, TextoOpc
from app.schemas.empeno import Autorizacion, ClienteMini
from app.schemas.identificador import TipoIdentificador
from app.schemas.identificador import normalizar as normalizar_identificador

CATEGORIAS_GASTO = ["Alquiler", "Servicios", "Sueldos", "Impuestos", "Mantenimiento", "Útiles y suministros",
                    "Transporte", "Publicidad", "Seguridad", "Entrega voluntaria", "Otros"]


# ---------- Inventario ----------
class FotoInvOut(Esquema):
    id: int
    carpeta: str
    archivo: str


class ProductoOut(Esquema):
    id: int
    codigo: str
    sucursal_id: int
    categoria: Ref
    descripcion: str
    marca: str | None
    modelo: str | None
    tipo_identificador: str | None
    serie: str | None
    color: str | None
    estado_conservacion: str
    accesorios: str | None
    observaciones: str | None
    ubicacion: str | None
    origen: str
    articulo_empeno_id: int | None
    compra_id: int | None
    costo: Decimal
    precio_venta: Decimal | None
    precio_minimo: Decimal | None
    estado: str
    fecha_ingreso: datetime
    motivo_baja: str | None
    fotos: list[FotoInvOut]


class ProductoEditar(BaseModel):
    descripcion: str = Field(min_length=3, max_length=250)
    marca: TextoOpc = Field(default=None, max_length=80)
    modelo: TextoOpc = Field(default=None, max_length=80)
    tipo_identificador: TipoIdentificador | None = None
    serie: TextoOpc = Field(default=None, max_length=80)
    color: TextoOpc = Field(default=None, max_length=40)
    estado_conservacion: Literal["NUEVO", "BUENO", "REGULAR", "MALO"]
    accesorios: TextoOpc = Field(default=None, max_length=250)
    observaciones: TextoOpc = Field(default=None, max_length=500)
    ubicacion: TextoOpc = Field(default=None, max_length=60)
    precio_venta: Decimal = Field(gt=0, decimal_places=2)
    precio_minimo: Decimal | None = Field(default=None, ge=0, decimal_places=2)

    @model_validator(mode="after")
    def _minimo(self):
        if self.precio_minimo is not None and self.precio_minimo > self.precio_venta:
            raise ValueError("El precio mínimo no puede ser mayor que el precio de venta")
        self.tipo_identificador, self.serie = normalizar_identificador(self.tipo_identificador, self.serie)
        return self


class BajaIn(BaseModel):
    motivo: str = Field(min_length=5, max_length=300)


# ---------- Compras ----------
class ArticuloCompraIn(BaseModel):
    categoria_id: int
    descripcion: str = Field(min_length=3, max_length=250)
    marca: TextoOpc = Field(default=None, max_length=80)
    modelo: TextoOpc = Field(default=None, max_length=80)
    tipo_identificador: TipoIdentificador | None = None
    serie: TextoOpc = Field(default=None, max_length=80)
    color: TextoOpc = Field(default=None, max_length=40)
    estado_conservacion: Literal["NUEVO", "BUENO", "REGULAR", "MALO"]
    accesorios: TextoOpc = Field(default=None, max_length=250)
    observaciones: TextoOpc = Field(default=None, max_length=500)
    precio_compra: Decimal = Field(gt=0, decimal_places=2)
    precio_venta: Decimal | None = Field(default=None, gt=0, decimal_places=2)

    @model_validator(mode="after")
    def _identificador(self):
        self.tipo_identificador, self.serie = normalizar_identificador(self.tipo_identificador, self.serie)
        return self


class CompraIn(BaseModel):
    cliente_id: int
    articulos: list[ArticuloCompraIn] = Field(min_length=1, max_length=20)
    metodo_pago: str = "EFECTIVO"
    referencia: TextoOpc = Field(default=None, max_length=60)
    observaciones: TextoOpc = Field(default=None, max_length=1000)


class CompraOut(Esquema):
    id: int
    codigo: str
    fecha: datetime
    cliente: ClienteMini
    usuario: UsuarioMini
    total: Decimal
    metodo_pago: str
    referencia: str | None
    observaciones: str | None
    estado: str
    motivo_anulacion: str | None
    productos: list[ProductoOut]


class AnularIn(BaseModel):
    motivo: str = Field(min_length=5, max_length=300)


# ---------- Ventas y apartados ----------
class LineaIn(BaseModel):
    producto_id: int
    precio: Decimal = Field(gt=0, decimal_places=2)


class VentaIn(BaseModel):
    cliente_id: int | None = None
    lineas: list[LineaIn] = Field(min_length=1, max_length=30)
    metodo_pago: str = "EFECTIVO"
    referencia: TextoOpc = Field(default=None, max_length=60)
    autorizacion: Autorizacion | None = None
    # Afectación al IGV elegida en la venta; sin valor se usa la de la sede
    afectacion_igv: Literal["GRAVADO", "EXONERADO"] | None = None


class DetalleVentaOut(Esquema):
    id: int
    producto_id: int
    descripcion: str
    precio_lista: Decimal
    precio: Decimal
    costo: Decimal


class ComprobanteMini(Esquema):
    id: int
    tipo: str
    numero_completo: str
    estado: str
    enlace_pdf: str | None
    descripcion_sunat: str | None


class VentaOut(Esquema):
    id: int
    codigo: str
    fecha: datetime
    cliente: ClienteMini | None
    usuario: UsuarioMini
    apartado_id: int | None
    subtotal: Decimal
    descuento: Decimal
    total: Decimal
    igv: Decimal
    afectacion_igv: str
    costo_total: Decimal
    metodo_pago: str | None
    referencia: str | None
    autorizado_por: UsuarioMini | None
    estado: str
    motivo_anulacion: str | None
    detalles: list[DetalleVentaOut]
    comprobante: ComprobanteMini | None = None


class ApartadoIn(BaseModel):
    cliente_id: int
    lineas: list[LineaIn] = Field(min_length=1, max_length=10)
    pago_inicial: Decimal = Field(gt=0, decimal_places=2)
    metodo_pago: str = "EFECTIVO"
    referencia: TextoOpc = Field(default=None, max_length=60)
    autorizacion: Autorizacion | None = None
    # Afectación al IGV de la venta que se generará; sin valor se usa la de la sede
    afectacion_igv: Literal["GRAVADO", "EXONERADO"] | None = None


class AbonoIn(BaseModel):
    monto: Decimal = Field(gt=0, decimal_places=2)
    metodo_pago: str = "EFECTIVO"
    referencia: TextoOpc = Field(default=None, max_length=60)


class CancelarApartadoIn(BaseModel):
    motivo: str = Field(min_length=5, max_length=300)
    metodo_pago: str = "EFECTIVO"  # medio por el que se devuelve
    sin_penalidad: bool = False  # requiere permiso apartados.cancelar + motivo


class DetalleApartadoOut(Esquema):
    id: int
    producto_id: int
    descripcion: str
    precio_lista: Decimal
    precio: Decimal


class PagoApartadoOut(Esquema):
    id: int
    codigo: str
    fecha: datetime
    monto: Decimal
    saldo_despues: Decimal
    metodo_pago: str
    referencia: str | None
    usuario: UsuarioMini


class ApartadoOut(Esquema):
    id: int
    codigo: str
    fecha: datetime
    fecha_limite: date
    cliente: ClienteMini
    usuario: UsuarioMini
    total: Decimal
    pagado: Decimal
    saldo: Decimal
    estado: str
    penalidad: Decimal
    devuelto: Decimal
    motivo_cancelacion: str | None
    fecha_cierre: datetime | None
    afectacion_igv: str | None
    detalles: list[DetalleApartadoOut]
    pagos: list[PagoApartadoOut]
    vencido: bool = False
    venta_id: int | None = None


# ---------- Gastos ----------
class GastoIn(BaseModel):
    fecha: date | None = None
    categoria: str = Field(min_length=2, max_length=30)
    descripcion: str = Field(min_length=3, max_length=250)
    monto: Decimal = Field(gt=0, decimal_places=2)
    metodo_pago: str = "EFECTIVO"
    referencia: TextoOpc = Field(default=None, max_length=60)
    comprobante: TextoOpc = Field(default=None, max_length=60)
    proveedor: TextoOpc = Field(default=None, max_length=150)
    desde_caja: bool = True


class GastoOut(Esquema):
    id: int
    codigo: str
    fecha: date
    categoria: str
    descripcion: str
    monto: Decimal
    metodo_pago: str
    referencia: str | None
    comprobante: str | None
    proveedor: str | None
    desde_caja: bool
    anulado: bool
    motivo_anulacion: str | None
    usuario: UsuarioMini
    creado_en: datetime
