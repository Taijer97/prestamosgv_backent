import re
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator

from app.schemas.comun import Esquema, TextoOpc

TipoDocumento = Literal["DNI", "CE", "RUC", "PASAPORTE"]

PATRONES_DOCUMENTO = {
    "DNI": (r"^\d{8}$", "El DNI debe tener 8 dígitos"),
    "CE": (r"^[A-Za-z0-9]{8,12}$", "El carné de extranjería debe tener entre 8 y 12 caracteres"),
    "RUC": (r"^(10|15|17|20)\d{9}$", "El RUC debe tener 11 dígitos y empezar con 10, 15, 17 o 20"),
    "PASAPORTE": (r"^[A-Za-z0-9]{6,12}$", "El pasaporte debe tener entre 6 y 12 caracteres"),
}


class ReferenciaIn(BaseModel):
    nombre: str = Field(min_length=2, max_length=150)
    parentesco: TextoOpc = Field(default=None, max_length=50)
    telefono: TextoOpc = Field(default=None, max_length=20)
    direccion: TextoOpc = Field(default=None, max_length=250)


class ReferenciaOut(Esquema):
    id: int
    nombre: str
    parentesco: str | None
    telefono: str | None
    direccion: str | None


class ClienteIn(BaseModel):
    tipo_documento: TipoDocumento
    numero_documento: str = Field(min_length=6, max_length=15)
    nombres: TextoOpc = Field(default=None, max_length=100)
    apellido_paterno: TextoOpc = Field(default=None, max_length=60)
    apellido_materno: TextoOpc = Field(default=None, max_length=60)
    razon_social: TextoOpc = Field(default=None, max_length=200)
    fecha_nacimiento: date | None = None
    sexo: Literal["M", "F"] | None = None
    estado_civil: TextoOpc = Field(default=None, max_length=20)
    ocupacion: TextoOpc = Field(default=None, max_length=100)
    centro_trabajo: TextoOpc = Field(default=None, max_length=150)
    ingreso_mensual: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    limite_credito: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    telefono: TextoOpc = Field(default=None, max_length=20)
    telefono_alterno: TextoOpc = Field(default=None, max_length=20)
    email: EmailStr | None = None
    direccion: TextoOpc = Field(default=None, max_length=250)
    distrito: TextoOpc = Field(default=None, max_length=80)
    provincia: TextoOpc = Field(default=None, max_length=80)
    departamento: TextoOpc = Field(default=None, max_length=80)
    referencia_direccion: TextoOpc = Field(default=None, max_length=250)
    observaciones: TextoOpc = Field(default=None, max_length=2000)
    referencias: list[ReferenciaIn] = Field(default=[], max_length=10)

    @field_validator("email", "sexo", "fecha_nacimiento", "ingreso_mensual", "limite_credito", mode="before")
    @classmethod
    def _vacio_a_none(cls, v):
        return None if v == "" else v

    @model_validator(mode="after")
    def _validar(self):
        self.numero_documento = self.numero_documento.strip().upper()
        patron, mensaje = PATRONES_DOCUMENTO[self.tipo_documento]
        if not re.match(patron, self.numero_documento):
            raise ValueError(mensaje)
        if self.tipo_documento == "RUC" and self.numero_documento.startswith("20"):
            if not self.razon_social:
                raise ValueError("La razón social es obligatoria para RUC de empresa")
        elif not (self.nombres and self.apellido_paterno):
            raise ValueError("Nombres y apellido paterno son obligatorios")
        if self.fecha_nacimiento and self.fecha_nacimiento > date.today():
            raise ValueError("La fecha de nacimiento no puede ser futura")
        return self


class ListaNegraIn(BaseModel):
    en_lista_negra: bool
    motivo: TextoOpc = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _motivo(self):
        if self.en_lista_negra and not self.motivo:
            raise ValueError("Indique el motivo para agregar a la lista negra")
        return self


class ClienteResumen(Esquema):
    id: int
    tipo_documento: str
    numero_documento: str
    nombre_completo: str
    telefono: str | None
    distrito: str | None
    calificacion: str | None
    en_lista_negra: bool
    activo: bool
    foto: str | None
    creado_en: datetime


class ClienteOut(ClienteResumen):
    nombres: str | None
    apellido_paterno: str | None
    apellido_materno: str | None
    razon_social: str | None
    fecha_nacimiento: date | None
    sexo: str | None
    estado_civil: str | None
    ocupacion: str | None
    centro_trabajo: str | None
    ingreso_mensual: Decimal | None
    limite_credito: Decimal | None
    telefono_alterno: str | None
    email: str | None
    direccion: str | None
    provincia: str | None
    departamento: str | None
    referencia_direccion: str | None
    documento_frontal: str | None
    documento_reverso: str | None
    firma: str | None
    motivo_lista_negra: str | None
    fecha_lista_negra: datetime | None
    observaciones: str | None
    sucursal_id: int | None
    referencias: list[ReferenciaOut]
