from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import decodificar_token
from app.core.sedes import fijar_sede
from app.models import Usuario

_bearer = HTTPBearer(auto_error=False)


def usuario_actual(
    request: Request,
    cred: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> Usuario:
    no_autorizado = HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        "Sesión no válida o expirada",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if cred is None:
        raise no_autorizado
    payload = decodificar_token(cred.credentials)
    if not payload or not str(payload.get("sub", "")).isdigit():
        raise no_autorizado
    usuario = db.get(Usuario, int(payload["sub"]))
    if usuario is None or not usuario.activo or payload.get("tv") != usuario.token_version:
        raise no_autorizado
    fijar_sede(db, request, usuario)  # sede activa de esta petición (cabecera X-Sede)
    # Cierra la transacción de lectura: devuelve la conexión al pool mientras la petición espera turno para correr
    # el endpoint. Sin esto, con muchas peticiones a la vez las conexiones quedan tomadas por peticiones que esperan
    # un hilo libre y los hilos por peticiones que esperan conexión (se traba hasta el timeout del pool).
    # Rol, permisos, sucursal y sedes ya vienen cargados (joined/selectin) y la sesión no expira objetos al hacer commit.
    db.commit()
    return usuario


def requiere(codigo: str):
    """Dependencia que exige un permiso (`modulo.accion`)."""

    def _verificar(usuario: Usuario = Depends(usuario_actual)) -> Usuario:
        if not usuario.tiene_permiso(codigo):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"No tiene permiso: {codigo}")
        return usuario

    return _verificar
