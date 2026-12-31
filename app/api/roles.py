from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import requiere
from app.models import Permiso, Rol, Usuario
from app.schemas.comun import Mensaje
from app.schemas.seguridad import AccionCatalogo, ModuloCatalogo, RolIn, RolOut
from app.services.auditoria import registrar
from app.services.catalogo_permisos import EXCLUSIVOS_DESARROLLADOR, MODULOS, MODULOS_DESARROLLADOR, NOMBRES_ACCION

router = APIRouter(tags=["Roles y permisos"])


def _salida(db: Session, rol: Rol) -> RolOut:
    total = db.scalar(select(func.count()).select_from(Usuario).where(Usuario.rol_id == rol.id)) or 0
    # Los permisos exclusivos del Desarrollador no se listan: no son asignables desde Roles
    if rol.es_sistema:
        ids = list(db.scalars(select(Permiso.id).where(Permiso.codigo.not_in(EXCLUSIVOS_DESARROLLADOR))))
    else:
        ids = [p.id for p in rol.permisos if p.codigo not in EXCLUSIVOS_DESARROLLADOR]
    return RolOut(
        id=rol.id,
        nombre=rol.nombre,
        descripcion=rol.descripcion,
        es_sistema=rol.es_sistema,
        es_desarrollador=rol.es_desarrollador,
        activo=rol.activo,
        permiso_ids=sorted(ids),
        total_usuarios=total,
    )


def _obtener(db: Session, rol_id: int) -> Rol:
    rol = db.get(Rol, rol_id)
    if rol is None:
        raise HTTPException(404, "Rol no encontrado")
    return rol


def _permisos(db: Session, ids: list[int]) -> list[Permiso]:
    permisos = list(db.scalars(select(Permiso).where(Permiso.id.in_(set(ids))))) if ids else []
    if len(permisos) != len(set(ids)):
        raise HTTPException(400, "Uno o más permisos no existen")
    if any(p.codigo in EXCLUSIVOS_DESARROLLADOR for p in permisos):
        raise HTTPException(400, "Los permisos de Desarrollador y Auditoría son exclusivos del rol Desarrollador")
    return permisos


def _nombre_libre(db: Session, nombre: str, excepto_id: int | None = None) -> None:
    consulta = select(Rol).where(func.lower(Rol.nombre) == nombre.lower())
    if excepto_id:
        consulta = consulta.where(Rol.id != excepto_id)
    if db.scalar(consulta):
        raise HTTPException(409, "Ya existe un rol con ese nombre")


@router.get("/permisos/catalogo", response_model=list[ModuloCatalogo])
def catalogo(db: Session = Depends(get_db), _: Usuario = Depends(requiere("roles.ver"))):
    por_codigo = {p.codigo: p for p in db.scalars(select(Permiso))}
    resultado = []
    for modulo, (nombre, acciones) in MODULOS.items():
        if modulo in MODULOS_DESARROLLADOR:
            continue
        items = [
            AccionCatalogo(id=p.id, codigo=p.codigo, accion=a, nombre=NOMBRES_ACCION.get(a, a))
            for a in acciones
            if (p := por_codigo.get(f"{modulo}.{a}"))
        ]
        resultado.append(ModuloCatalogo(modulo=modulo, nombre=nombre, acciones=items))
    return resultado


@router.get("/roles", response_model=list[RolOut])
def listar(db: Session = Depends(get_db), _: Usuario = Depends(requiere("roles.ver"))):
    return [_salida(db, r) for r in db.scalars(select(Rol).order_by(Rol.es_sistema.desc(), Rol.nombre))]


@router.get("/roles/{rol_id}", response_model=RolOut)
def obtener(rol_id: int, db: Session = Depends(get_db), _: Usuario = Depends(requiere("roles.ver"))):
    return _salida(db, _obtener(db, rol_id))


@router.post("/roles", response_model=RolOut, status_code=201)
def crear(
    datos: RolIn,
    request: Request,
    db: Session = Depends(get_db),
    actual: Usuario = Depends(requiere("roles.crear")),
):
    nombre = datos.nombre.strip()
    _nombre_libre(db, nombre)
    rol = Rol(nombre=nombre, descripcion=datos.descripcion, activo=datos.activo,
              permisos=_permisos(db, datos.permiso_ids))
    db.add(rol)
    db.flush()
    registrar(db, request=request, usuario=actual, accion="CREAR", entidad="roles", entidad_id=rol.id,
              descripcion=f"Rol {rol.nombre}",
              despues={"nombre": rol.nombre, "permisos": sorted(p.codigo for p in rol.permisos)})
    db.commit()
    return _salida(db, rol)


@router.put("/roles/{rol_id}", response_model=RolOut)
def actualizar(
    rol_id: int,
    datos: RolIn,
    request: Request,
    db: Session = Depends(get_db),
    actual: Usuario = Depends(requiere("roles.editar")),
):
    rol = _obtener(db, rol_id)
    if rol.es_sistema:
        raise HTTPException(400, f"El rol {rol.nombre} es del sistema y no se puede modificar")
    nombre = datos.nombre.strip()
    _nombre_libre(db, nombre, rol.id)
    antes = {"nombre": rol.nombre, "activo": rol.activo, "permisos": sorted(p.codigo for p in rol.permisos)}
    rol.nombre = nombre
    rol.descripcion = datos.descripcion
    rol.activo = datos.activo
    rol.permisos = _permisos(db, datos.permiso_ids)
    despues = {"nombre": rol.nombre, "activo": rol.activo, "permisos": sorted(p.codigo for p in rol.permisos)}
    registrar(db, request=request, usuario=actual, accion="EDITAR", entidad="roles", entidad_id=rol.id,
              descripcion=f"Rol {rol.nombre}", antes=antes, despues=despues)
    db.commit()
    return _salida(db, rol)


@router.delete("/roles/{rol_id}", response_model=Mensaje)
def eliminar(
    rol_id: int,
    request: Request,
    db: Session = Depends(get_db),
    actual: Usuario = Depends(requiere("roles.eliminar")),
):
    rol = _obtener(db, rol_id)
    if rol.es_sistema:
        raise HTTPException(400, f"El rol {rol.nombre} es del sistema y no se puede eliminar")
    if db.scalar(select(func.count()).select_from(Usuario).where(Usuario.rol_id == rol.id)):
        raise HTTPException(409, "El rol tiene usuarios asignados. Reasígnelos o desactive el rol.")
    registrar(db, request=request, usuario=actual, accion="ELIMINAR", entidad="roles", entidad_id=rol.id,
              descripcion=f"Rol {rol.nombre}")
    db.delete(rol)
    db.commit()
    return Mensaje(mensaje="Rol eliminado")
