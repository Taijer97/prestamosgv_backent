"""Verificación de DNI + PIN, compartida por el login y la autorización de supervisor con clave.

Protección:
- Tras MAX_INTENTOS_LOGIN fallos seguidos la cuenta se bloquea MINUTOS_BLOQUEO_LOGIN (o hasta que un administrador
  la desbloquee). Los fallos del login y de las autorizaciones cuentan juntos.
- Un DNI que no existe se comporta igual (mismo mensaje, mismos intentos restantes, mismo bloqueo y tiempo de
  respuesta): así no se puede averiguar qué DNI tienen cuenta.
"""

import re
from datetime import timedelta

from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.pin import PATRON_DNI
from app.core.security import hash_password, verificar_password
from app.core.tiempo import ahora
from app.models import Usuario
from app.services import almacen
from app.services.auditoria import registrar

# Hash de relleno: se verifica igual cuando el DNI no existe, para no delatarlo por el tiempo de respuesta
_HASH_RELLENO = hash_password("000000-relleno")


def _clave_desconocido(dni: str) -> str:
    return f"login:dni:{dni}"


def mensaje_bloqueo() -> str:
    return (f"Cuenta bloqueada por {settings.MAX_INTENTOS_LOGIN} intentos fallidos. Intente de nuevo en "
            f"{settings.MINUTOS_BLOQUEO_LOGIN} minutos o pida a un administrador que la desbloquee.")


def _incorrecto(restantes: int) -> str:
    if restantes == 1:
        return "DNI o PIN incorrectos. Le queda 1 intento antes del bloqueo."
    return f"DNI o PIN incorrectos. Le quedan {restantes} intentos antes del bloqueo."


def autenticar(db: Session, request: Request | None, dni: str, pin: str, *, codigo_error: int = 401,
               accion_fallo: str = "LOGIN_FALLIDO", registrado_por: Usuario | None = None) -> Usuario:
    """Devuelve el usuario si el DNI y el PIN son correctos; si no, cuenta el intento y lanza HTTPException.

    No revisa si el usuario está activo: eso lo decide quien llama (el login informa "desactivado").
    """
    dni = (dni or "").strip()
    momento = ahora()
    usuario = db.scalar(select(Usuario).where(Usuario.dni == dni)) if re.fullmatch(PATRON_DNI, dni) else None

    if usuario is not None:
        if usuario.bloqueado_hasta and usuario.bloqueado_hasta > momento:
            raise HTTPException(423, mensaje_bloqueo())
        if verificar_password(pin or "", usuario.password_hash):
            usuario.intentos_fallidos = 0
            usuario.bloqueado_hasta = None
            return usuario
        usuario.intentos_fallidos += 1
        restantes = settings.MAX_INTENTOS_LOGIN - usuario.intentos_fallidos
        if restantes <= 0:
            usuario.bloqueado_hasta = momento + timedelta(minutes=settings.MINUTOS_BLOQUEO_LOGIN)
            usuario.intentos_fallidos = 0
        registrar(db, request=request, usuario=registrado_por or usuario, accion=accion_fallo, entidad="usuarios",
                  entidad_id=usuario.id,
                  descripcion="Cuenta bloqueada por intentos fallidos" if restantes <= 0 else None)
        db.commit()
    else:
        verificar_password(pin or "", _HASH_RELLENO)
        clave = _clave_desconocido(dni)
        if int(almacen.obtener(clave) or 0) >= settings.MAX_INTENTOS_LOGIN:
            raise HTTPException(423, mensaje_bloqueo())
        restantes = settings.MAX_INTENTOS_LOGIN - almacen.incrementar(clave, settings.MINUTOS_BLOQUEO_LOGIN * 60)

    if restantes <= 0:
        raise HTTPException(423, mensaje_bloqueo())
    raise HTTPException(codigo_error, _incorrecto(restantes))
