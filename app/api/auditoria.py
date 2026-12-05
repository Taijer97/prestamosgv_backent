from datetime import date, datetime, time

from fastapi import APIRouter, Depends, Query
from sqlalchemy import distinct, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import requiere
from app.models import Bitacora, Usuario
from app.schemas.auditoria import BitacoraOut
from app.schemas.comun import Pagina, paginar

router = APIRouter(prefix="/auditoria", tags=["Auditoría"])


@router.get("", response_model=Pagina[BitacoraOut])
def listar(
    usuario_id: int | None = None,
    entidad: str | None = None,
    accion: str | None = None,
    entidad_id: str | None = None,
    desde: date | None = None,
    hasta: date | None = None,
    pagina: int = Query(1, ge=1),
    tamano: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _: Usuario = Depends(requiere("auditoria.ver")),
):
    consulta = select(Bitacora).order_by(Bitacora.fecha.desc(), Bitacora.id.desc())
    if usuario_id:
        consulta = consulta.where(Bitacora.usuario_id == usuario_id)
    if entidad:
        consulta = consulta.where(Bitacora.entidad == entidad)
    if accion:
        consulta = consulta.where(Bitacora.accion == accion)
    if entidad_id:
        consulta = consulta.where(Bitacora.entidad_id == entidad_id)
    if desde:
        consulta = consulta.where(Bitacora.fecha >= datetime.combine(desde, time.min))
    if hasta:
        consulta = consulta.where(Bitacora.fecha <= datetime.combine(hasta, time.max))
    items, total = paginar(db, consulta, pagina, tamano)
    return Pagina(items=items, total=total, pagina=pagina, tamano=tamano)


@router.get("/filtros")
def filtros(db: Session = Depends(get_db), _: Usuario = Depends(requiere("auditoria.ver"))):
    return {
        "entidades": sorted(db.scalars(select(distinct(Bitacora.entidad)))),
        "acciones": sorted(db.scalars(select(distinct(Bitacora.accion)))),
    }
