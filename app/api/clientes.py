from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import requiere
from app.core.tiempo import ahora
from app.models import Cliente, ReferenciaCliente, Usuario
from app.schemas.cliente import ClienteIn, ClienteOut, ClienteResumen, ListaNegraIn
from app.schemas.comun import Mensaje, Pagina, paginar
from app.services import archivos
from app.services.auditoria import diferencias, registrar, snapshot

router = APIRouter(prefix="/clientes", tags=["Clientes"])

SUBCARPETA = "clientes"
TipoArchivo = Literal["foto", "documento_frontal", "documento_reverso", "firma"]


def _obtener(db: Session, cliente_id: int) -> Cliente:
    c = db.get(Cliente, cliente_id)
    if c is None:
        raise HTTPException(404, "Cliente no encontrado")
    return c


def _documento_libre(db: Session, tipo: str, numero: str, excepto_id: int | None = None) -> None:
    consulta = select(Cliente).where(Cliente.tipo_documento == tipo, Cliente.numero_documento == numero)
    if excepto_id:
        consulta = consulta.where(Cliente.id != excepto_id)
    existente = db.scalar(consulta)
    if existente:
        raise HTTPException(409, f"Ya existe un cliente con {tipo} {numero}: {existente.nombre_completo}")


def _validar_edad(db: Session, datos: ClienteIn) -> None:
    from app.models import Parametro

    if not datos.fecha_nacimiento:
        return
    p = db.get(Parametro, "cliente_mayoria_edad")
    minima = int(p.valor) if p else 18
    hoy = ahora().date()
    n = datos.fecha_nacimiento
    edad = hoy.year - n.year - ((hoy.month, hoy.day) < (n.month, n.day))
    if edad < minima:
        raise HTTPException(400, f"El cliente debe tener al menos {minima} años")


def _referencias(datos: ClienteIn) -> list[ReferenciaCliente]:
    return [ReferenciaCliente(**r.model_dump()) for r in datos.referencias]


@router.get("", response_model=Pagina[ClienteResumen])
def listar(
    q: str | None = Query(None, max_length=100),
    lista_negra: bool | None = None,
    activo: bool | None = True,
    pagina: int = Query(1, ge=1),
    tamano: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    _: Usuario = Depends(requiere("clientes.ver")),
):
    consulta = select(Cliente).order_by(Cliente.creado_en.desc(), Cliente.id.desc())
    if q:
        patron = f"%{q.strip()}%"
        consulta = consulta.where(
            or_(
                Cliente.numero_documento.ilike(patron),
                Cliente.nombres.ilike(patron),
                Cliente.apellido_paterno.ilike(patron),
                Cliente.apellido_materno.ilike(patron),
                Cliente.razon_social.ilike(patron),
                Cliente.telefono.ilike(patron),
                func.concat(Cliente.nombres, " ", Cliente.apellido_paterno).ilike(patron),
            )
        )
    if lista_negra is not None:
        consulta = consulta.where(Cliente.en_lista_negra.is_(lista_negra))
    if activo is not None:
        consulta = consulta.where(Cliente.activo.is_(activo))
    items, total = paginar(db, consulta, pagina, tamano)
    return Pagina(items=items, total=total, pagina=pagina, tamano=tamano)


@router.get("/documento/{tipo}/{numero}", response_model=ClienteOut)
def buscar_por_documento(
    tipo: str, numero: str, db: Session = Depends(get_db), _: Usuario = Depends(requiere("clientes.ver"))
):
    c = db.scalar(
        select(Cliente).where(Cliente.tipo_documento == tipo.upper(), Cliente.numero_documento == numero.upper())
    )
    if c is None:
        raise HTTPException(404, "Cliente no registrado")
    return c


@router.get("/{cliente_id}", response_model=ClienteOut)
def obtener(cliente_id: int, db: Session = Depends(get_db), _: Usuario = Depends(requiere("clientes.ver"))):
    return _obtener(db, cliente_id)


@router.post("", response_model=ClienteOut, status_code=201)
def crear(
    datos: ClienteIn,
    request: Request,
    db: Session = Depends(get_db),
    actual: Usuario = Depends(requiere("clientes.crear")),
):
    _documento_libre(db, datos.tipo_documento, datos.numero_documento)
    _validar_edad(db, datos)
    c = Cliente(
        **datos.model_dump(exclude={"referencias"}),
        referencias=_referencias(datos),
        sucursal_id=actual.sede_activa_id or actual.sucursal_id,
        creado_por_id=actual.id,
    )
    db.add(c)
    db.flush()
    registrar(db, request=request, usuario=actual, accion="CREAR", entidad="clientes", entidad_id=c.id,
              descripcion=f"{c.tipo_documento} {c.numero_documento} - {c.nombre_completo}", despues=snapshot(c))
    db.commit()
    db.refresh(c)
    return c


@router.put("/{cliente_id}", response_model=ClienteOut)
def actualizar(
    cliente_id: int,
    datos: ClienteIn,
    request: Request,
    db: Session = Depends(get_db),
    actual: Usuario = Depends(requiere("clientes.editar")),
):
    c = _obtener(db, cliente_id)
    _documento_libre(db, datos.tipo_documento, datos.numero_documento, c.id)
    _validar_edad(db, datos)
    antes = snapshot(c)
    antes["referencias"] = [r.nombre for r in c.referencias]
    for campo, valor in datos.model_dump(exclude={"referencias"}).items():
        setattr(c, campo, valor)
    c.referencias = _referencias(datos)
    despues = snapshot(c)
    despues["referencias"] = [r.nombre for r in c.referencias]
    a, d = diferencias(antes, despues)
    registrar(db, request=request, usuario=actual, accion="EDITAR", entidad="clientes", entidad_id=c.id,
              descripcion=f"{c.tipo_documento} {c.numero_documento} - {c.nombre_completo}", antes=a, despues=d)
    db.commit()
    db.refresh(c)
    return c


@router.post("/{cliente_id}/lista-negra", response_model=ClienteOut)
def lista_negra(
    cliente_id: int,
    datos: ListaNegraIn,
    request: Request,
    db: Session = Depends(get_db),
    actual: Usuario = Depends(requiere("clientes.lista_negra")),
):
    c = _obtener(db, cliente_id)
    c.en_lista_negra = datos.en_lista_negra
    c.motivo_lista_negra = datos.motivo if datos.en_lista_negra else None
    c.fecha_lista_negra = ahora() if datos.en_lista_negra else None
    accion = "LISTA_NEGRA_AGREGAR" if datos.en_lista_negra else "LISTA_NEGRA_QUITAR"
    registrar(db, request=request, usuario=actual, accion=accion, entidad="clientes", entidad_id=c.id,
              descripcion=f"{c.nombre_completo}. Motivo: {datos.motivo or '-'}")
    db.commit()
    return c


@router.delete("/{cliente_id}", response_model=Mensaje)
def desactivar(
    cliente_id: int,
    request: Request,
    db: Session = Depends(get_db),
    actual: Usuario = Depends(requiere("clientes.eliminar")),
):
    # Baja lógica: el historial de operaciones del cliente se conserva
    c = _obtener(db, cliente_id)
    c.activo = False
    registrar(db, request=request, usuario=actual, accion="DESACTIVAR", entidad="clientes", entidad_id=c.id,
              descripcion=c.nombre_completo)
    db.commit()
    return Mensaje(mensaje="Cliente desactivado")


@router.post("/{cliente_id}/reactivar", response_model=ClienteOut)
def reactivar(
    cliente_id: int,
    request: Request,
    db: Session = Depends(get_db),
    actual: Usuario = Depends(requiere("clientes.editar")),
):
    c = _obtener(db, cliente_id)
    c.activo = True
    registrar(db, request=request, usuario=actual, accion="REACTIVAR", entidad="clientes", entidad_id=c.id,
              descripcion=c.nombre_completo)
    db.commit()
    return c


@router.post("/{cliente_id}/archivos/{tipo}", response_model=ClienteOut)
async def subir_archivo(
    cliente_id: int,
    tipo: TipoArchivo,
    request: Request,
    archivo: UploadFile = File(...),
    db: Session = Depends(get_db),
    actual: Usuario = Depends(requiere("clientes.editar")),
):
    c = _obtener(db, cliente_id)
    nombre = await archivos.guardar_imagen(archivo, SUBCARPETA)
    anterior = getattr(c, tipo)
    setattr(c, tipo, nombre)
    registrar(db, request=request, usuario=actual, accion="SUBIR_ARCHIVO", entidad="clientes", entidad_id=c.id,
              descripcion=f"{tipo} de {c.nombre_completo}")
    db.commit()
    archivos.eliminar(SUBCARPETA, anterior)
    return c


@router.get("/archivos/{nombre}")
def ver_archivo(nombre: str, _: Usuario = Depends(requiere("clientes.ver"))):
    # Los documentos de identidad no se sirven públicamente: requieren sesión y permiso
    return FileResponse(archivos.ruta_segura(SUBCARPETA, nombre), headers={"Cache-Control": "private, max-age=3600"})
