from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.schemas.auditoria import UsuarioMini
from app.schemas.comun import Esquema, Ref, TextoOpc
from app.schemas.identificador import TipoIdentificador
from app.schemas.identificador import normalizar as normalizar_identificador

Dinero = Decimal


# ---------- Categorías ----------
class CategoriaIn(BaseModel):
    nombre: str = Field(min_length=2, max_length=80)
    descripcion: TextoOpc = Field(default=None, max_length=250)
    porcentaje_prestamo: Decimal = Field(gt=0, le=100, decimal_places=2)
    tasa_interes_mensual: Decimal = Field(ge=0, le=100, decimal_places=3)
    plazo_dias: int = Field(ge=1, le=365)
    dias_gracia: int = Field(ge=0, le=180)
    tasa_mora_diaria: Decimal = Field(ge=0, le=10, decimal_places=3)
    dias_minimos_cobro: int = Field(ge=0, le=365)
    activo: bool = True


class CategoriaOut(Esquema):
    id: int
    nombre: str
    descripcion: str | None
    porcentaje_prestamo: Decimal
    tasa_interes_mensual: Decimal
    plazo_dias: int
    dias_gracia: int
    tasa_mora_diaria: Decimal
    dias_minimos_cobro: int
    activo: bool


# ---------- Empeños ----------
class ArticuloIn(BaseModel):
    categoria_id: int
    descripcion: str = Field(min_length=3, max_length=250)
    marca: TextoOpc = Field(default=None, max_length=80)
    modelo: TextoOpc = Field(default=None, max_length=80)
    tipo_identificador: TipoIdentificador | None = None
    serie: TextoOpc = Field(default=None, max_length=80)
    color: TextoOpc = Field(default=None, max_length=40)
    estado_conservacion: Literal["NUEVO", "BUENO", "REGULAR", "MALO"]
    accesorios: TextoOpc = Field(default=None, max_length=250)
    valor_tasacion: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    observaciones: TextoOpc = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _identificador(self):
        self.tipo_identificador, self.serie = normalizar_identificador(self.tipo_identificador, self.serie)
        return self


class CondicionesIn(BaseModel):
    """Condiciones distintas a las de la categoría (requiere permiso empenos.modificar_tasa)."""

    tasa_interes_mensual: Decimal = Field(ge=0, le=100, decimal_places=3)
    tasa_mora_diaria: Decimal = Field(ge=0, le=10, decimal_places=3)
    plazo_dias: int = Field(ge=1, le=365)
    dias_gracia: int = Field(ge=0, le=180)
    dias_minimos_cobro: int = Field(ge=0, le=365)


class EmpenoIn(BaseModel):
    cliente_id: int
    articulos: list[ArticuloIn] = Field(min_length=1, max_length=20)
    monto_prestamo: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    metodo_desembolso: str = "EFECTIVO"
    referencia_desembolso: TextoOpc = Field(default=None, max_length=60)
    condiciones: CondicionesIn | None = None
    observaciones: TextoOpc = Field(default=None, max_length=1000)


class Autorizacion(BaseModel):
    """Autorización de supervisor: con su DNI y PIN, o con una solicitud aprobada a distancia."""

    dni: str | None = Field(default=None, max_length=20)
    pin: str | None = Field(default=None, max_length=20)
    solicitud_id: str | None = Field(default=None, max_length=32)

    @model_validator(mode="after")
    def _una_forma(self):
        if not self.solicitud_id and not (self.dni and self.pin):
            raise ValueError("Indique el DNI y el PIN del supervisor, o una autorización aprobada")
        return self


class PagoIn(BaseModel):
    monto_capital: Decimal = Field(default=Decimal("0"), ge=0, decimal_places=2)
    descuento: Decimal = Field(default=Decimal("0"), ge=0, decimal_places=2)
    motivo_descuento: TextoOpc = Field(default=None, max_length=250)
    metodo_pago: str = "EFECTIVO"
    referencia: TextoOpc = Field(default=None, max_length=60)
    autorizacion: Autorizacion | None = None

    @model_validator(mode="after")
    def _motivo(self):
        if self.descuento > 0 and not self.motivo_descuento:
            raise ValueError("Indique el motivo del descuento")
        return self


class AnularIn(BaseModel):
    motivo: str = Field(min_length=5, max_length=300)


class EntregaIn(BaseModel):
    """Entrega voluntaria: el cliente deja los bienes para cancelar la deuda antes del remate."""

    motivo: str = Field(min_length=5, max_length=300)
    # Lo que la casa decide entregarle al cliente (0 = nada); como máximo, tasación − deuda
    diferencia: Decimal = Field(default=Decimal("0"), ge=0, max_digits=12, decimal_places=2)
    metodo_pago: str = "EFECTIVO"
    referencia: TextoOpc = Field(default=None, max_length=60)
    autorizacion: Autorizacion | None = None


class EntregaOut(Esquema):
    id: int
    fecha: datetime
    motivo: str
    capital: Decimal
    interes: Decimal
    mora: Decimal
    deuda: Decimal
    valor_tasacion: Decimal
    diferencia: Decimal
    metodo_pago: str | None
    referencia: str | None
    gasto_id: int | None
    usuario: UsuarioMini
    autorizado_por: UsuarioMini | None


class LiquidacionOut(BaseModel):
    fecha: date
    capital: Decimal
    dias_transcurridos: int
    dias_cobrados: int
    interes: Decimal
    dias_atraso: int
    mora: Decimal
    minimo_refrendo: Decimal
    total_desempeno: Decimal
    fecha_limite_gracia: date
    estado: str


class FotoOut(Esquema):
    id: int
    archivo: str


class ArticuloOut(Esquema):
    id: int
    categoria: Ref
    descripcion: str
    marca: str | None
    modelo: str | None
    tipo_identificador: str | None
    serie: str | None
    color: str | None
    estado_conservacion: str
    accesorios: str | None
    valor_tasacion: Decimal
    observaciones: str | None
    estado: str
    fotos: list[FotoOut]


class PagoOut(Esquema):
    id: int
    codigo: str
    fecha: datetime
    tipo: str
    dias_cobrados: int
    dias_atraso: int
    interes: Decimal
    mora: Decimal
    descuento: Decimal
    capital: Decimal
    total: Decimal
    capital_antes: Decimal
    capital_despues: Decimal
    vencimiento_anterior: date
    vencimiento_nuevo: date | None
    metodo_pago: str
    referencia: str | None
    motivo_descuento: str | None
    usuario: UsuarioMini
    autorizado_por: UsuarioMini | None


class ClienteMini(Esquema):
    id: int
    tipo_documento: str
    numero_documento: str
    nombre_completo: str
    telefono: str | None
    en_lista_negra: bool


class EmpenoResumen(Esquema):
    id: int
    codigo: str
    fecha: datetime
    cliente: ClienteMini
    capital_pendiente: Decimal
    fecha_vencimiento: date
    estado: str
    articulos_texto: str


class EmpenoOut(Esquema):
    id: int
    codigo: str
    fecha: datetime
    sucursal: Ref
    cliente: ClienteMini
    usuario: UsuarioMini
    categoria: Ref
    fecha_inicio: date
    fecha_vencimiento: date
    valor_tasacion: Decimal
    capital_inicial: Decimal
    capital_pendiente: Decimal
    tasa_interes_mensual: Decimal
    tasa_mora_diaria: Decimal
    plazo_dias: int
    dias_gracia: int
    dias_minimos_cobro: int
    estado: str
    fecha_cierre: datetime | None
    motivo_anulacion: str | None
    metodo_desembolso: str
    total_refrendos: int
    observaciones: str | None
    articulos: list[ArticuloOut]
    pagos: list[PagoOut]
    entrega: EntregaOut | None = None
    liquidacion: LiquidacionOut | None = None
