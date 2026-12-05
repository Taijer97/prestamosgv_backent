from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.auditoria import UsuarioMini
from app.schemas.comun import Esquema, Ref, TextoOpc


class MetodoPagoOut(Esquema):
    codigo: str
    nombre: str
    es_efectivo: bool
    requiere_referencia: bool
    activo: bool


class AbrirCajaIn(BaseModel):
    monto_apertura: Decimal = Field(ge=0, max_digits=12, decimal_places=2)


class MovimientoIn(BaseModel):
    tipo: Literal["INGRESO", "EGRESO"]
    monto: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    metodo_pago: str = "EFECTIVO"
    referencia: TextoOpc = Field(default=None, max_length=60)
    descripcion: str = Field(min_length=3, max_length=250)


class ConteoMetodoIn(BaseModel):
    contado: Decimal = Field(max_digits=12, decimal_places=2)  # lo que realmente llegó (app, banco, POS)
    verificados: list[int] = Field(default=[], max_length=2000)  # movimientos marcados como revisados


class CerrarCajaIn(BaseModel):
    efectivo_contado: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    conteo_metodos: dict[str, ConteoMetodoIn] = {}
    detalle_arqueo: dict[str, int] | None = None
    observaciones: TextoOpc = Field(default=None, max_length=500)


class MovimientoOut(Esquema):
    id: int
    fecha: datetime
    tipo: str
    concepto: str
    descripcion: str
    monto: Decimal
    metodo_pago: str
    referencia: str | None
    empeno_id: int | None
    pago_empeno_id: int | None


class SesionOut(Esquema):
    id: int
    sucursal: Ref
    usuario: UsuarioMini
    estado: str
    fecha_apertura: datetime
    monto_apertura: Decimal
    fecha_cierre: datetime | None
    efectivo_esperado: Decimal | None
    efectivo_contado: Decimal | None
    diferencia: Decimal | None
    diferencia_total: Decimal | None
    observaciones_cierre: str | None


class SesionDetalle(SesionOut):
    detalle_arqueo: dict | None
    arqueo_metodos: dict | None
    movimientos: list[MovimientoOut]
    resumen: dict
