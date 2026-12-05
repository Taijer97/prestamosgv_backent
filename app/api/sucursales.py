from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import requiere, usuario_actual
from app.models import Sucursal, Usuario
from app.schemas.comun import Mensaje
from app.schemas.empresa import SucursalIn, SucursalOut
from app.services.auditoria import diferencias, registrar, snapshot

router = APIRouter(prefix="/sucursales", tags=["Sucursales"])


def _obtener(db: Session, sucursal_id: int) -> Sucursal:
    s = db.get(Sucursal, sucursal_id)
    if s is None:
        raise HTTPException(404, "Sucursal no encontrada")
    return s


def _codigo_libre(db: Session, codigo: str, excepto_id: int | None = None) -> None:
    consulta = select(Sucursal).where(Sucursal.codigo == codigo)
    if excepto_id:
        consulta = consulta.where(Sucursal.id != excepto_id)
    if db.scalar(consulta):
        raise HTTPException(409, "Ya existe una sucursal con ese código")


def _otras_activas(db: Session, excepto_id: int) -> int:
    return db.scalar(
        select(func.count()).select_from(Sucursal).where(Sucursal.activa.is_(True), Sucursal.id != excepto_id)
    ) or 0


# Cualquier usuario autenticado puede listar sucursales (se usan en formularios)
@router.get("", response_model=list[SucursalOut])
def listar(db: Session = Depends(get_db), _: Usuario = Depends(usuario_actual)):
    return list(db.scalars(select(Sucursal).order_by(Sucursal.nombre)))


@router.get("/{sucursal_id}", response_model=SucursalOut)
def obtener(sucursal_id: int, db: Session = Depends(get_db), _: Usuario = Depends(requiere("sucursales.ver"))):
    return _obtener(db, sucursal_id)


@router.post("", response_model=SucursalOut, status_code=201)
def crear(
    datos: SucursalIn,
    request: Request,
    db: Session = Depends(get_db),
    actual: Usuario = Depends(requiere("sucursales.crear")),
):
    codigo = datos.codigo.upper()
    _codigo_libre(db, codigo)
    s = Sucursal(**datos.model_dump(exclude={"codigo"}), codigo=codigo)
    db.add(s)
    db.flush()
    registrar(db, request=request, usuario=actual, accion="CREAR", entidad="sucursales", entidad_id=s.id,
              descripcion=f"Sucursal {s.nombre}", despues=snapshot(s))
    db.commit()
    return s


@router.put("/{sucursal_id}", response_model=SucursalOut)
def actualizar(
    sucursal_id: int,
    datos: SucursalIn,
    request: Request,
    db: Session = Depends(get_db),
    actual: Usuario = Depends(requiere("sucursales.editar")),
):
    s = _obtener(db, sucursal_id)
    codigo = datos.codigo.upper()
    _codigo_libre(db, codigo, s.id)
    if s.activa and not datos.activa and _otras_activas(db, s.id) == 0:
        raise HTTPException(400, "Debe existir al menos una sucursal activa")
    antes = snapshot(s)
    for campo, valor in datos.model_dump(exclude={"codigo"}).items():
        setattr(s, campo, valor)
    s.codigo = codigo
    a, d = diferencias(antes, snapshot(s))
    registrar(db, request=request, usuario=actual, accion="EDITAR", entidad="sucursales", entidad_id=s.id,
              descripcion=f"Sucursal {s.nombre}", antes=a, despues=d)
    db.commit()
    return s


@router.delete("/{sucursal_id}", response_model=Mensaje)
def desactivar(
    sucursal_id: int,
    request: Request,
    db: Session = Depends(get_db),
    actual: Usuario = Depends(requiere("sucursales.eliminar")),
):
    s = _obtener(db, sucursal_id)
    if s.activa and _otras_activas(db, s.id) == 0:
        raise HTTPException(400, "Debe existir al menos una sucursal activa")
    s.activa = False
    registrar(db, request=request, usuario=actual, accion="DESACTIVAR", entidad="sucursales", entidad_id=s.id,
              descripcion=f"Sucursal {s.nombre}")
    db.commit()
    return Mensaje(mensaje="Sucursal desactivada")
