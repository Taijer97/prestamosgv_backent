"""Parámetros de configuración con caché (Redis, o memoria del proceso).

Se leen en casi cada operación (tasas, IGV, plazos…). Se guardan todos juntos en la caché y se invalidan
automáticamente cuando alguien modifica la tabla `parametros` (ver services/eventos.py).
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import redis as conexion
from app.models import Parametro
from app.services import almacen

CLAVE = "cache:parametros"


def _segundos() -> int:
    # Con Redis la caché es compartida y se invalida para todos; sin Redis cada proceso guarda su copia un rato corto
    return 600 if conexion.activo() else 30


def todos(db: Session) -> dict[str, str]:
    datos = almacen.obtener_json(CLAVE)
    if datos is None:
        datos = {p.clave: p.valor for p in db.scalars(select(Parametro))}
        almacen.guardar_json(CLAVE, datos, _segundos())
    return datos


def valor(db: Session, clave: str, defecto: str) -> str:
    return todos(db).get(clave, defecto)


def invalidar() -> None:
    almacen.borrar(CLAVE)
