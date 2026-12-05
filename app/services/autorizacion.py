from fastapi import HTTPException, Request
from sqlalchemy.orm import Session

from app.models import Usuario
from app.schemas.empeno import Autorizacion
from app.services import acceso
from app.services import solicitudes_autorizacion as solicitudes


def autorizar(db: Session, request: Request, actual: Usuario, aut: Autorizacion | None, permiso: str, *,
              operacion: str | None = None, referencia_id: int | None = None, monto=None) -> Usuario:
    """Quién autoriza una excepción: el propio usuario si tiene el permiso, o un supervisor.

    El supervisor autoriza con su DNI y PIN en esta pantalla, o a distancia desde su sesión (solicitud aprobada, que
    debe coincidir con `operacion`, `referencia_id` y `monto`). Los intentos fallidos cuentan para el bloqueo
    del supervisor (3 intentos) y quedan en la bitácora.
    """
    if actual.tiene_permiso(permiso):
        return actual
    if aut is None:
        raise HTTPException(403, "Esta operación requiere la autorización de un supervisor")
    if aut.solicitud_id:
        return solicitudes.consumir(db, actual, aut.solicitud_id, permiso, operacion, referencia_id, monto)
    # DNI + PIN del supervisor: los fallos cuentan para su bloqueo (3 intentos) y quedan en la bitácora
    sup = acceso.autenticar(db, request, aut.dni, aut.pin, codigo_error=403, accion_fallo="AUTORIZACION_FALLIDA",
                            registrado_por=actual)
    if not sup.activo:
        raise HTTPException(403, "El supervisor indicado está desactivado")
    if sup.id == actual.id:
        raise HTTPException(403, "La autorización debe darla otro usuario")
    if not sup.tiene_permiso(permiso):
        raise HTTPException(403, "El supervisor indicado no tiene permiso para autorizar esta operación")
    return sup
