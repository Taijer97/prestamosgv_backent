from pydantic import BaseModel, EmailStr, Field, field_validator

from app.schemas.comun import Esquema, TextoOpc


class EmpresaIn(BaseModel):
    ruc: TextoOpc = Field(default=None, pattern=r"^(10|15|17|20)\d{9}$")
    razon_social: str = Field(min_length=2, max_length=200)
    nombre_comercial: str = Field(min_length=2, max_length=200)
    direccion: TextoOpc = Field(default=None, max_length=250)
    telefono: TextoOpc = Field(default=None, max_length=20)
    email: EmailStr | None = None
    web: TextoOpc = Field(default=None, max_length=120)

    @field_validator("email", mode="before")
    @classmethod
    def _email_vacio(cls, v):
        return v or None


class EmpresaOut(Esquema):
    ruc: str | None
    razon_social: str
    nombre_comercial: str
    direccion: str | None
    telefono: str | None
    email: str | None
    web: str | None


class SucursalIn(BaseModel):
    codigo: str = Field(min_length=2, max_length=10, pattern=r"^[A-Za-z0-9_-]+$")
    nombre: str = Field(min_length=2, max_length=100)
    direccion: TextoOpc = Field(default=None, max_length=250)
    distrito: TextoOpc = Field(default=None, max_length=80)
    provincia: TextoOpc = Field(default=None, max_length=80)
    departamento: TextoOpc = Field(default=None, max_length=80)
    telefono: TextoOpc = Field(default=None, max_length=20)
    email: EmailStr | None = None
    activa: bool = True
    serie_boleta: TextoOpc = Field(default=None, pattern=r"^B[A-Z0-9]{3}$")
    serie_factura: TextoOpc = Field(default=None, pattern=r"^F[A-Z0-9]{3}$")
    codigo_sunat: str = Field(default="0000", pattern=r"^\d{4}$")  # establecimiento anexo en SUNAT
    exonerada_igv: bool = False
    leyenda_exoneracion: TextoOpc = Field(default=None, max_length=200)

    @field_validator("email", mode="before")
    @classmethod
    def _email_vacio(cls, v):
        return v or None


class SucursalOut(Esquema):
    id: int
    codigo: str
    nombre: str
    direccion: str | None
    distrito: str | None
    provincia: str | None
    departamento: str | None
    telefono: str | None
    email: str | None
    activa: bool
    serie_boleta: str | None
    serie_factura: str | None
    codigo_sunat: str
    exonerada_igv: bool
    leyenda_exoneracion: str | None


class ParametroOut(Esquema):
    clave: str
    valor: str
    tipo: str
    grupo: str
    descripcion: str
    opciones: str | None
