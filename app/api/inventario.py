from decimal import Decimal

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.sedes import en_sede, exigir_misma_sede
from app.core.deps import requiere
from app.models import InventarioFoto, ProductoInventario, Usuario
from app.schemas.comercial import BajaIn, FotoInvOut, ProductoEditar, ProductoOut
from app.schemas.comun import Mensaje, Pagina, paginar
from app.services import archivos, pdf
from app.services.auditoria import diferencias, registrar, snapshot
from app.services.empenos import sincronizar_estados

router = APIRouter(prefix="/inventario", tags=["Inventario"])

CARPETAS = {"inventario", "articulos"}
MAX_FOTOS = 6


def _obtener(db: Session, usuario: Usuario, producto_id: int) -> ProductoInventario:
    p = db.get(ProductoInventario, producto_id)
    if p is None:
        raise HTTPException(404, "Artículo no encontrado")
    exigir_misma_sede(db, usuario, p.sucursal_id, "Este artículo")
    return p


@router.get("/resumen")
def resumen(db: Session = Depends(get_db), actual: Usuario = Depends(requiere("inventario.ver"))):
    sincronizar_estados(db)
    filas = db.execute(
        select(ProductoInventario.estado, func.count(), func.sum(ProductoInventario.costo),
               func.sum(ProductoInventario.precio_venta))
        .where(*en_sede(actual, ProductoInventario.sucursal_id)).group_by(ProductoInventario.estado)
    ).all()
    return {e: {"cantidad": n, "costo": str(c or 0), "valor_venta": str(v or 0)} for e, n, c, v in filas}


@router.get("", response_model=Pagina[ProductoOut])
def listar(
    q: str | None = Query(None, max_length=100),
    estado: str | None = None,
    origen: str | None = None,
    categoria_id: int | None = None,
    pagina: int = Query(1, ge=1),
    tamano: int = Query(24, ge=1, le=100),
    db: Session = Depends(get_db),
    actual: Usuario = Depends(requiere("inventario.ver")),
):
    sincronizar_estados(db)
    consulta = (select(ProductoInventario).where(*en_sede(actual, ProductoInventario.sucursal_id))
                .order_by(ProductoInventario.fecha_ingreso.desc(), ProductoInventario.id.desc()))
    if q:
        patron = f"%{q.strip()}%"
        consulta = consulta.where(or_(ProductoInventario.codigo.ilike(patron), ProductoInventario.descripcion.ilike(patron),
                                      ProductoInventario.marca.ilike(patron), ProductoInventario.modelo.ilike(patron),
                                      ProductoInventario.serie.ilike(patron)))
    if estado:
        consulta = consulta.where(ProductoInventario.estado == estado)
    if origen:
        consulta = consulta.where(ProductoInventario.origen == origen)
    if categoria_id:
        consulta = consulta.where(ProductoInventario.categoria_id == categoria_id)
    items, total = paginar(db, consulta, pagina, tamano)
    return Pagina(items=items, total=total, pagina=pagina, tamano=tamano)


@router.get("/{producto_id}", response_model=ProductoOut)
def obtener(producto_id: int, db: Session = Depends(get_db), actual: Usuario = Depends(requiere("inventario.ver"))):
    return _obtener(db, actual, producto_id)


@router.put("/{producto_id}", response_model=ProductoOut)
def editar(producto_id: int, datos: ProductoEditar, request: Request, db: Session = Depends(get_db),
           actual: Usuario = Depends(requiere("inventario.editar"))):
    p = _obtener(db, actual, producto_id)
    if p.estado in ("VENDIDO", "BAJA"):
        raise HTTPException(409, f"No se puede editar un artículo {p.estado.lower()}")
    antes = snapshot(p)
    for campo, valor in datos.model_dump().items():
        setattr(p, campo, valor)
    if p.precio_minimo is None:
        p.precio_minimo = p.precio_venta
    if p.estado == "POR_PRECIAR":
        p.estado = "DISPONIBLE"
    a, d = diferencias(antes, snapshot(p))
    registrar(db, request=request, usuario=actual, accion="EDITAR", entidad="inventario", entidad_id=p.id,
              descripcion=f"{p.codigo} {p.descripcion}", antes=a, despues=d)
    db.commit()
    return p


@router.post("/{producto_id}/baja", response_model=ProductoOut)
def dar_de_baja(producto_id: int, datos: BajaIn, request: Request, db: Session = Depends(get_db),
                actual: Usuario = Depends(requiere("inventario.editar"))):
    p = _obtener(db, actual, producto_id)
    if p.estado not in ("POR_PRECIAR", "DISPONIBLE"):
        raise HTTPException(409, f"No se puede dar de baja un artículo {p.estado.lower()}")
    p.estado = "BAJA"
    p.motivo_baja = datos.motivo
    registrar(db, request=request, usuario=actual, accion="BAJA", entidad="inventario", entidad_id=p.id,
              descripcion=f"{p.codigo}: {datos.motivo} (costo S/ {p.costo})")
    db.commit()
    return p


@router.post("/{producto_id}/fotos", response_model=FotoInvOut, status_code=201)
async def subir_foto(producto_id: int, request: Request, archivo: UploadFile = File(...), db: Session = Depends(get_db),
                     actual: Usuario = Depends(requiere("inventario.editar"))):
    p = _obtener(db, actual, producto_id)
    if len(p.fotos) >= MAX_FOTOS:
        raise HTTPException(400, f"Máximo {MAX_FOTOS} fotos por artículo")
    nombre = await archivos.guardar_imagen(archivo, "inventario")
    foto = InventarioFoto(producto_id=p.id, carpeta="inventario", archivo=nombre)
    db.add(foto)
    registrar(db, request=request, usuario=actual, accion="SUBIR_ARCHIVO", entidad="inventario", entidad_id=p.id)
    db.commit()
    return foto


@router.delete("/fotos/{foto_id}", response_model=Mensaje)
def eliminar_foto(foto_id: int, db: Session = Depends(get_db), actual: Usuario = Depends(requiere("inventario.editar"))):
    foto = db.get(InventarioFoto, foto_id)
    if foto is None:
        raise HTTPException(404, "Foto no encontrada")
    exigir_misma_sede(db, actual, foto.producto.sucursal_id, "Este artículo")
    carpeta, nombre = foto.carpeta, foto.archivo
    db.delete(foto)
    db.commit()
    if carpeta == "inventario":  # las fotos heredadas del empeño siguen siendo parte de ese expediente
        archivos.eliminar(carpeta, nombre)
    return Mensaje(mensaje="Foto eliminada")


@router.get("/archivos/{carpeta}/{nombre}")
def ver_foto(carpeta: str, nombre: str, actual: Usuario = Depends(requiere("inventario.ver"))):
    if carpeta not in CARPETAS:
        raise HTTPException(404, "Archivo no encontrado")
    return FileResponse(archivos.ruta_segura(carpeta, nombre), headers={"Cache-Control": "private, max-age=3600"})


@router.get("/{producto_id}/etiqueta.pdf")
def etiqueta(producto_id: int, db: Session = Depends(get_db), actual: Usuario = Depends(requiere("inventario.ver"))):
    p = _obtener(db, actual, producto_id)
    if p.precio_venta is None:
        raise HTTPException(409, "El artículo aún no tiene precio")
    return Response(pdf.etiqueta_producto(db, p), media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="etiqueta-{p.codigo}.pdf"'})


def costo_total(productos: list[ProductoInventario]) -> Decimal:
    return sum((p.costo for p in productos), Decimal("0"))
