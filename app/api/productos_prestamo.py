from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import requiere, usuario_actual
from app.models import ProductoPrestamo, Usuario
from app.schemas.comun import Mensaje
from app.schemas.prestamo import ProductoIn, ProductoOut
from app.services.auditoria import diferencias, registrar, snapshot

router = APIRouter(prefix="/productos-prestamo", tags=["Productos de préstamo"])


def _obtener(db: Session, producto_id: int) -> ProductoPrestamo:
    p = db.get(ProductoPrestamo, producto_id)
    if p is None:
        raise HTTPException(404, "Producto no encontrado")
    return p


def _nombre_libre(db: Session, nombre: str, excepto_id: int | None = None) -> None:
    consulta = select(ProductoPrestamo).where(func.lower(ProductoPrestamo.nombre) == nombre.lower())
    if excepto_id:
        consulta = consulta.where(ProductoPrestamo.id != excepto_id)
    if db.scalar(consulta):
        raise HTTPException(409, "Ya existe un producto con ese nombre")


def _datos(datos: ProductoIn) -> dict:
    d = datos.model_dump()
    d["nombre"] = d["nombre"].strip()
    d["frecuencias"] = ",".join(dict.fromkeys(datos.frecuencias))
    return d


@router.get("", response_model=list[ProductoOut])
def listar(db: Session = Depends(get_db), _: Usuario = Depends(usuario_actual)):
    return list(db.scalars(select(ProductoPrestamo).order_by(ProductoPrestamo.nombre)))


@router.post("", response_model=ProductoOut, status_code=201)
def crear(datos: ProductoIn, request: Request, db: Session = Depends(get_db),
          actual: Usuario = Depends(requiere("productos_prestamo.crear"))):
    _nombre_libre(db, datos.nombre.strip())
    p = ProductoPrestamo(**_datos(datos))
    db.add(p)
    db.flush()
    registrar(db, request=request, usuario=actual, accion="CREAR", entidad="productos_prestamo", entidad_id=p.id,
              descripcion=p.nombre, despues=snapshot(p))
    db.commit()
    return p


@router.put("/{producto_id}", response_model=ProductoOut)
def actualizar(producto_id: int, datos: ProductoIn, request: Request, db: Session = Depends(get_db),
               actual: Usuario = Depends(requiere("productos_prestamo.editar"))):
    p = _obtener(db, producto_id)
    _nombre_libre(db, datos.nombre.strip(), p.id)
    antes = snapshot(p)
    for campo, valor in _datos(datos).items():
        setattr(p, campo, valor)
    db.flush()
    a, d = diferencias(antes, snapshot(p))
    registrar(db, request=request, usuario=actual, accion="EDITAR", entidad="productos_prestamo", entidad_id=p.id,
              descripcion=p.nombre, antes=a, despues=d)
    db.commit()
    return p


@router.delete("/{producto_id}", response_model=Mensaje)
def desactivar(producto_id: int, request: Request, db: Session = Depends(get_db),
               actual: Usuario = Depends(requiere("productos_prestamo.eliminar"))):
    p = _obtener(db, producto_id)
    p.activo = False
    registrar(db, request=request, usuario=actual, accion="DESACTIVAR", entidad="productos_prestamo",
              entidad_id=p.id, descripcion=p.nombre)
    db.commit()
    return Mensaje(mensaje="Producto desactivado")
