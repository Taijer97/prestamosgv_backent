from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import usuario_actual
from app.models import Usuario
from app.services import solicitudes_autorizacion as svc

router = APIRouter(prefix="/autorizaciones", tags=["Autorizaciones"])


class SolicitudIn(BaseModel):
    operacion: str = Field(pattern=r"^(EMPENO_PAGO|PRESTAMO_PAGO|VENTA|EMPENO_ENTREGA)$")
    referencia_id: int | None = None
    monto: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    descripcion: str = Field(min_length=3, max_length=300)


class DecisionIn(BaseModel):
    motivo: str | None = Field(default=None, max_length=200)


@router.post("", status_code=201)
def solicitar(datos: SolicitudIn, actual: Usuario = Depends(usuario_actual)):
    """El cajero pide autorización; la reciben en vivo los supervisores conectados de su sucursal."""
    return svc.crear(actual, datos.operacion, datos.referencia_id, datos.monto, datos.descripcion)


@router.get("/pendientes")
def pendientes(actual: Usuario = Depends(usuario_actual)):
    return svc.pendientes(actual)


@router.get("/{solicitud_id}")
def ver(solicitud_id: str, actual: Usuario = Depends(usuario_actual)):
    s = svc.obtener(solicitud_id)
    if s is None or not svc.puede_ver(actual, s):
        raise HTTPException(404, "La solicitud no existe o ya venció")
    return s


@router.post("/{solicitud_id}/aprobar")
def aprobar(solicitud_id: str, datos: DecisionIn, request: Request, db: Session = Depends(get_db),
            actual: Usuario = Depends(usuario_actual)):
    return svc.resolver(db, request, actual, solicitud_id, True, datos.motivo)


@router.post("/{solicitud_id}/rechazar")
def rechazar(solicitud_id: str, datos: DecisionIn, request: Request, db: Session = Depends(get_db),
             actual: Usuario = Depends(usuario_actual)):
    return svc.resolver(db, request, actual, solicitud_id, False, datos.motivo)


@router.delete("/{solicitud_id}")
def cancelar(solicitud_id: str, actual: Usuario = Depends(usuario_actual)):
    return svc.cancelar(actual, solicitud_id)
