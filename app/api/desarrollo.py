"""Apartado Desarrollador: habilitar o deshabilitar apartados, marcadores («Nuevo», «En desarrollo»…) y aviso global.

Los ajustes los lee cualquier usuario conectado (el menú los necesita) y solo los cambia quien tiene el permiso
`desarrollador.gestionar`. Ocultar un apartado es de presentación: no reemplaza a los permisos de cada rol.
"""

from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy.orm import Session
from typing_extensions import Annotated

from app.core.database import get_db
from app.core.deps import requiere, usuario_actual
from app.models import AjustesDesarrollo, Usuario
from app.services.auditoria import registrar
from app.services.desarrollo import PERMISO

router = APIRouter(prefix="/desarrollo", tags=["Desarrollador"])

Marcador = Literal["NUEVO", "DESARROLLO", "BETA", "MANTENIMIENTO"]
Clave = Annotated[str, StringConstraints(pattern=r"^[a-z0-9_./-]{1,60}$")]


class Apartado(BaseModel):
    habilitado: bool = True
    marcador: Marcador | None = None


class Ajustes(BaseModel):
    apartados: dict[Clave, Apartado] = Field(default_factory=dict, max_length=200)
    aviso_activo: bool = False
    aviso_texto: str | None = Field(default=None, max_length=300)
    aviso_nivel: Literal["info", "alerta", "peligro"] = "info"


def _ajustes(db: Session) -> AjustesDesarrollo:
    a = db.get(AjustesDesarrollo, 1)
    if a is None:
        a = AjustesDesarrollo(id=1, apartados={}, aviso_activo=False, aviso_nivel="info")
        db.add(a)
        db.flush()
    return a


def _salida(a: AjustesDesarrollo) -> Ajustes:
    return Ajustes(apartados=a.apartados or {}, aviso_activo=a.aviso_activo, aviso_texto=a.aviso_texto,
                   aviso_nivel=a.aviso_nivel)


@router.get("", response_model=Ajustes)
def obtener(db: Session = Depends(get_db), _: Usuario = Depends(usuario_actual)):
    return _salida(_ajustes(db))


@router.put("", response_model=Ajustes)
def actualizar(datos: Ajustes, request: Request, db: Session = Depends(get_db),
               actual: Usuario = Depends(requiere(PERMISO))):
    a = _ajustes(db)
    antes = _salida(a).model_dump()
    # Solo se guarda lo que difiere de «habilitado y sin marcador»
    a.apartados = {k: v.model_dump() for k, v in sorted(datos.apartados.items())
                   if not v.habilitado or v.marcador}
    a.aviso_activo = datos.aviso_activo and bool((datos.aviso_texto or "").strip())
    a.aviso_texto = (datos.aviso_texto or "").strip() or None
    a.aviso_nivel = datos.aviso_nivel
    despues = _salida(a).model_dump()
    cambios = [k for k in antes if antes[k] != despues[k]]
    if cambios:
        registrar(db, request=request, usuario=actual, accion="EDITAR", entidad="ajustes_desarrollo", entidad_id=1,
                  antes={k: antes[k] for k in cambios}, despues={k: despues[k] for k in cambios})
    db.commit()
    return _salida(a)
