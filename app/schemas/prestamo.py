from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.auditoria import UsuarioMini
from app.schemas.comun import Esquema, Ref, TextoOpc
from app.schemas.empeno import Autorizacion, ClienteMini

Frecuencia = Literal["SEMANAL", "QUINCENAL", "MENSUAL"]
Metodo = Literal["FRANCES", "FLAT"]


# ---------- Productos ----------
class ProductoIn(BaseModel):
    nombre: str = Field(min_length=2, max_length=80)
    descripcion: TextoOpc = Field(default=None, max_length=250)
    tasa_interes_mensual: Decimal = Field(ge=0, le=100, decimal_places=3)
    metodo_calculo: Metodo = "FRANCES"
    tasa_mora_diaria: Decimal = Field(ge=0, le=10, decimal_places=3)
    dias_gracia_mora: int = Field(ge=0, le=60)
    monto_minimo: Decimal = Field(gt=0, decimal_places=2)
    monto_maximo: Decimal = Field(gt=0, decimal_places=2)
    cuotas_maximas: int = Field(ge=1, le=120)
    frecuencias: list[Frecuencia] = Field(min_length=1)
    requiere_aval: bool = False
    activo: bool = True

    @model_validator(mode="after")
    def _rango(self):
        if self.monto_minimo > self.monto_maximo:
            raise ValueError("El monto mínimo no puede ser mayor que el máximo")
        return self


class ProductoOut(Esquema):
    id: int
    nombre: str
    descripcion: str | None
    tasa_interes_mensual: Decimal
    metodo_calculo: str
    tasa_mora_diaria: Decimal
    dias_gracia_mora: int
    monto_minimo: Decimal
    monto_maximo: Decimal
    cuotas_maximas: int
    frecuencias: list[str]
    requiere_aval: bool
    activo: bool

    @field_validator("frecuencias", mode="before")
    @classmethod
    def _lista(cls, v):
        return v.split(",") if isinstance(v, str) else v


# ---------- Simulación y solicitud ----------
class SimulacionIn(BaseModel):
    monto: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    tasa_interes_mensual: Decimal = Field(ge=0, le=100)
    numero_cuotas: int = Field(ge=1, le=120)
    frecuencia: Frecuencia
    metodo_calculo: Metodo = "FRANCES"
    fecha_primera_cuota: date | None = None


class FilaOut(BaseModel):
    numero: int
    fecha_vencimiento: date
    capital: Decimal
    interes: Decimal
    monto: Decimal
    saldo_despues: Decimal


class SimulacionOut(BaseModel):
    cuota: Decimal
    total_intereses: Decimal
    total_pagar: Decimal
    tcea: Decimal
    cronograma: list[FilaOut]


class AvalIn(BaseModel):
    cliente_id: int | None = None
    tipo_documento: Literal["DNI", "CE", "RUC", "PASAPORTE"] = "DNI"
    numero_documento: str = Field(min_length=6, max_length=15)
    nombre: str = Field(min_length=3, max_length=200)
    telefono: TextoOpc = Field(default=None, max_length=20)
    direccion: TextoOpc = Field(default=None, max_length=250)
    relacion: TextoOpc = Field(default=None, max_length=50)


class PrestamoIn(BaseModel):
    cliente_id: int
    producto_id: int
    monto: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    numero_cuotas: int = Field(ge=1, le=120)
    frecuencia: Frecuencia
    tasa_interes_mensual: Decimal | None = Field(default=None, ge=0, le=100)  # None = la del producto
    proposito: TextoOpc = Field(default=None, max_length=250)
    tipo_garantia: Literal["SIN_GARANTIA", "AVAL", "GARANTIA"] = "SIN_GARANTIA"
    descripcion_garantia: TextoOpc = Field(default=None, max_length=500)
    valor_garantia: Decimal | None = Field(default=None, ge=0, decimal_places=2)
    avales: list[AvalIn] = Field(default=[], max_length=3)
    ingreso_mensual: Decimal | None = Field(default=None, ge=0, decimal_places=2)
    gastos_mensuales: Decimal | None = Field(default=None, ge=0, decimal_places=2)
    observaciones_evaluacion: TextoOpc = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def _garantia(self):
        if self.tipo_garantia == "AVAL" and not self.avales:
            raise ValueError("Registre al menos un aval")
        if self.tipo_garantia == "GARANTIA" and not self.descripcion_garantia:
            raise ValueError("Describa la garantía")
        return self


class DecisionIn(BaseModel):
    observacion: TextoOpc = Field(default=None, max_length=300)


class RechazoIn(BaseModel):
    motivo: str = Field(min_length=5, max_length=300)


class DesembolsoIn(BaseModel):
    metodo_pago: str = "EFECTIVO"
    referencia: TextoOpc = Field(default=None, max_length=60)
    fecha_primera_cuota: date | None = None


class PagoPrestamoIn(BaseModel):
    tipo: Literal["CUOTA", "CANCELACION"] = "CUOTA"
    monto: Decimal = Field(default=Decimal("0"), ge=0, decimal_places=2)  # ignorado en CANCELACION
    descuento_mora: Decimal = Field(default=Decimal("0"), ge=0, decimal_places=2)
    motivo_descuento: TextoOpc = Field(default=None, max_length=250)
    metodo_pago: str = "EFECTIVO"
    referencia: TextoOpc = Field(default=None, max_length=60)
    autorizacion: Autorizacion | None = None

    @model_validator(mode="after")
    def _validar(self):
        if self.descuento_mora > 0 and not self.motivo_descuento:
            raise ValueError("Indique el motivo del descuento")
        if self.tipo == "CUOTA" and self.monto <= 0:
            raise ValueError("Indique el monto a pagar")
        return self


class AnularPrestamoIn(BaseModel):
    motivo: str = Field(min_length=5, max_length=300)


# ---------- Salidas ----------
class AvalOut(Esquema):
    id: int
    cliente_id: int | None
    tipo_documento: str
    numero_documento: str
    nombre: str
    telefono: str | None
    direccion: str | None
    relacion: str | None


class CuotaOut(BaseModel):
    numero: int
    fecha_vencimiento: date
    capital: Decimal
    interes: Decimal
    monto: Decimal
    saldo_despues: Decimal
    pagado: Decimal
    estado: str
    fecha_pago: date | None
    dias_atraso: int
    mora: Decimal
    pendiente: Decimal  # capital + interés + mora por pagar hoy


class DeudaOut(BaseModel):
    fecha: date
    saldo_capital: Decimal
    cuotas_vencidas: int
    dias_atraso: int
    vencido_capital: Decimal
    vencido_interes: Decimal
    mora: Decimal
    total_vencido: Decimal
    proxima_cuota: int | None
    proxima_fecha: date | None
    proxima_monto: Decimal
    interes_devengado: Decimal
    total_cancelacion: Decimal
    total_pendiente: Decimal


class PagoPrestamoOut(Esquema):
    id: int
    codigo: str
    fecha: datetime
    tipo: str
    total: Decimal
    aplicado_mora: Decimal
    aplicado_interes: Decimal
    aplicado_capital: Decimal
    descuento_mora: Decimal
    interes_no_devengado: Decimal
    saldo_capital_despues: Decimal
    detalle: list
    metodo_pago: str
    referencia: str | None
    motivo_descuento: str | None
    usuario: UsuarioMini
    autorizado_por: UsuarioMini | None


class PrestamoResumen(Esquema):
    id: int
    codigo: str
    fecha_solicitud: datetime
    cliente: ClienteMini
    producto: Ref
    monto: Decimal
    saldo_capital: Decimal
    numero_cuotas: int
    frecuencia: str
    cuota_referencial: Decimal
    estado: str
    dias_atraso: int = 0


class PrestamoOut(Esquema):
    id: int
    codigo: str
    fecha_solicitud: datetime
    sucursal: Ref
    cliente: ClienteMini
    producto: Ref
    usuario: UsuarioMini
    monto: Decimal
    tasa_interes_mensual: Decimal
    tcea: Decimal = Decimal("0")
    metodo_calculo: str
    frecuencia: str
    numero_cuotas: int
    tasa_mora_diaria: Decimal
    dias_gracia_mora: int
    cuota_referencial: Decimal
    total_intereses: Decimal
    proposito: str | None
    tipo_garantia: str
    descripcion_garantia: str | None
    valor_garantia: Decimal | None
    ingreso_mensual: Decimal | None
    gastos_mensuales: Decimal | None
    observaciones_evaluacion: str | None
    estado: str
    aprobado_por: UsuarioMini | None
    fecha_aprobacion: datetime | None
    motivo_rechazo: str | None
    fecha_desembolso: date | None
    metodo_desembolso: str | None
    saldo_capital: Decimal
    fecha_cierre: datetime | None
    motivo_anulacion: str | None
    avales: list[AvalOut]
    cronograma: list[CuotaOut] = []  # cuotas con su estado al día
    pagos: list[PagoPrestamoOut]
    deuda: DeudaOut | None = None
    cronograma_propuesto: list[FilaOut] = []
