from datetime import datetime

from pydantic import BaseModel, EmailStr, Field, field_validator

from app.core.pin import validar_dni, validar_pin
from app.schemas.comun import Esquema, Ref, TextoOpc


class LoginIn(BaseModel):
    dni: str = Field(min_length=1, max_length=20)
    pin: str = Field(min_length=1, max_length=20)


class SucursalSesion(BaseModel):
    id: int
    nombre: str
    exonerada_igv: bool = False


class UsuarioSesion(BaseModel):
    id: int
    username: str
    nombre_completo: str
    rol: Ref
    sucursal: SucursalSesion | None  # sede principal (la que se usa si no se elige otra)
    sedes: list[SucursalSesion] = []  # sedes en las que puede trabajar (la principal incluida)
    todas_las_sedes: bool = False  # puede elegir la vista consolidada de todas las sedes
    es_admin: bool
    es_desarrollador: bool = False
    debe_cambiar_password: bool
    tutorial_pendiente: bool = False  # aún no vio el tutorial de bienvenida
    permisos: list[str]


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    usuario: UsuarioSesion


class CambiarPinIn(BaseModel):
    pin_actual: str = Field(max_length=20)
    pin_nuevo: str

    _v = field_validator("pin_nuevo")(validar_pin)


# ---------- Usuarios ----------
class UsuarioBase(BaseModel):
    nombre_completo: str = Field(min_length=3, max_length=150)
    email: EmailStr | None = None
    telefono: TextoOpc = Field(default=None, max_length=20)
    rol_id: int
    sucursal_id: int | None = None  # sede principal
    sede_ids: list[int] = Field(default_factory=list, max_length=50)  # otras sedes donde puede trabajar

    @field_validator("email", mode="before")
    @classmethod
    def _email_vacio(cls, v):
        return v or None


class UsuarioCreate(UsuarioBase):
    username: str = Field(min_length=3, max_length=50, pattern=r"^[A-Za-z0-9._-]+$")
    dni: str
    pin: str  # PIN temporal: el usuario lo cambia al ingresar

    _d = field_validator("dni")(validar_dni)
    _v = field_validator("pin")(validar_pin)


class UsuarioUpdate(UsuarioBase):
    dni: str
    activo: bool = True

    _d = field_validator("dni")(validar_dni)


class ResetPinIn(BaseModel):
    pin: str

    _v = field_validator("pin")(validar_pin)


class RolRef(Ref):
    es_sistema: bool
    es_desarrollador: bool = False


class SucursalRef(Esquema):
    id: int
    nombre: str


class UsuarioOut(Esquema):
    id: int
    username: str
    dni: str | None
    nombre_completo: str
    email: str | None
    telefono: str | None
    rol: RolRef
    sucursal: SucursalRef | None
    sedes: list[SucursalRef]
    activo: bool
    debe_cambiar_password: bool
    ultimo_acceso: datetime | None
    bloqueado_hasta: datetime | None
    creado_en: datetime


# ---------- Roles y permisos ----------
class PermisoOut(Esquema):
    id: int
    codigo: str
    modulo: str
    accion: str
    descripcion: str


class AccionCatalogo(BaseModel):
    id: int
    codigo: str
    accion: str
    nombre: str


class ModuloCatalogo(BaseModel):
    modulo: str
    nombre: str
    acciones: list[AccionCatalogo]


class RolIn(BaseModel):
    nombre: str = Field(min_length=2, max_length=60)
    descripcion: TextoOpc = Field(default=None, max_length=200)
    activo: bool = True
    permiso_ids: list[int] = []


class RolOut(Esquema):
    id: int
    nombre: str
    descripcion: str | None
    es_sistema: bool
    es_desarrollador: bool = False
    activo: bool
    permiso_ids: list[int]
    total_usuarios: int = 0
