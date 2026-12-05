from datetime import datetime

from app.schemas.comun import Esquema


class UsuarioMini(Esquema):
    id: int
    username: str
    nombre_completo: str


class BitacoraOut(Esquema):
    id: int
    fecha: datetime
    usuario: UsuarioMini | None
    accion: str
    entidad: str
    entidad_id: str | None
    descripcion: str | None
    datos_antes: dict | None
    datos_despues: dict | None
    ip: str | None
