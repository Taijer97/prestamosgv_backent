from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import requiere, usuario_actual
from app.models import Categoria, Usuario
from app.schemas.comun import Mensaje
from app.schemas.empeno import CategoriaIn, CategoriaOut
from app.services.auditoria import diferencias, registrar, snapshot

router = APIRouter(prefix="/categorias", tags=["Categorías"])


def _obtener(db: Session, categoria_id: int) -> Categoria:
    c = db.get(Categoria, categoria_id)
    if c is None:
        raise HTTPException(404, "Categoría no encontrada")
    return c


def _nombre_libre(db: Session, nombre: str, excepto_id: int | None = None) -> None:
    consulta = select(Categoria).where(func.lower(Categoria.nombre) == nombre.lower())
    if excepto_id:
        consulta = consulta.where(Categoria.id != excepto_id)
    if db.scalar(consulta):
        raise HTTPException(409, "Ya existe una categoría con ese nombre")


# Las usan los formularios de empeño: basta con estar autenticado
@router.get("", response_model=list[CategoriaOut])
def listar(db: Session = Depends(get_db), _: Usuario = Depends(usuario_actual)):
    return list(db.scalars(select(Categoria).order_by(Categoria.nombre)))


@router.post("", response_model=CategoriaOut, status_code=201)
def crear(datos: CategoriaIn, request: Request, db: Session = Depends(get_db),
          actual: Usuario = Depends(requiere("categorias.crear"))):
    _nombre_libre(db, datos.nombre.strip())
    c = Categoria(**datos.model_dump())
    c.nombre = c.nombre.strip()
    db.add(c)
    db.flush()
    registrar(db, request=request, usuario=actual, accion="CREAR", entidad="categorias", entidad_id=c.id,
              descripcion=c.nombre, despues=snapshot(c))
    db.commit()
    return c


@router.put("/{categoria_id}", response_model=CategoriaOut)
def actualizar(categoria_id: int, datos: CategoriaIn, request: Request, db: Session = Depends(get_db),
               actual: Usuario = Depends(requiere("categorias.editar"))):
    c = _obtener(db, categoria_id)
    _nombre_libre(db, datos.nombre.strip(), c.id)
    antes = snapshot(c)
    for campo, valor in datos.model_dump().items():
        setattr(c, campo, valor)
    c.nombre = c.nombre.strip()
    db.flush()
    a, d = diferencias(antes, snapshot(c))
    registrar(db, request=request, usuario=actual, accion="EDITAR", entidad="categorias", entidad_id=c.id,
              descripcion=f"{c.nombre} (los empeños existentes conservan sus condiciones)", antes=a, despues=d)
    db.commit()
    return c


@router.delete("/{categoria_id}", response_model=Mensaje)
def desactivar(categoria_id: int, request: Request, db: Session = Depends(get_db),
               actual: Usuario = Depends(requiere("categorias.eliminar"))):
    c = _obtener(db, categoria_id)
    c.activo = False
    registrar(db, request=request, usuario=actual, accion="DESACTIVAR", entidad="categorias", entidad_id=c.id,
              descripcion=c.nombre)
    db.commit()
    return Mensaje(mensaje="Categoría desactivada")
