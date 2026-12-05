from datetime import date
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.sedes import en_sede, exigir_misma_sede
from app.core.deps import requiere
from app.models import Comprobante, Usuario, Venta
from app.schemas.comun import Esquema, Pagina, paginar
from app.services import facturacion as svc
from app.services.auditoria import registrar

router = APIRouter(tags=["Facturación electrónica"])

# Cliente HTTP inyectable (los tests lo reemplazan por uno simulado)
def proveedor() -> svc.Nubefact:
    return svc.Nubefact()


class ComprobanteOut(Esquema):
    id: int
    tipo: str
    serie: str
    numero: int
    numero_completo: str
    venta_id: int
    fecha_emision: date
    cliente_tipo_documento: str
    cliente_numero_documento: str
    cliente_nombre: str
    gravada: Decimal
    exonerada: Decimal
    igv: Decimal
    total: Decimal
    estado: str
    descripcion_sunat: str | None
    enlace_pdf: str | None
    enlace_xml: str | None
    intentos: int
    motivo_anulacion: str | None


class EmitirIn(BaseModel):
    tipo: Literal["BOLETA", "FACTURA"]


class AnularComprobanteIn(BaseModel):
    motivo: str = Field(min_length=5, max_length=100)


def _obtener(db: Session, usuario: Usuario, comprobante_id: int) -> Comprobante:
    c = db.get(Comprobante, comprobante_id)
    if c is None:
        raise HTTPException(404, "Comprobante no encontrado")
    exigir_misma_sede(db, usuario, c.sucursal_id, "Este comprobante")
    return c


@router.get("/comprobantes/estado")
def estado(db: Session = Depends(get_db), actual: Usuario = Depends(requiere("facturacion.ver"))):
    return {"activa": svc.activa(db), "proveedor_configurado": svc.proveedor_configurado()}


@router.get("/comprobantes", response_model=Pagina[ComprobanteOut])
def listar(
    q: str | None = Query(None, max_length=50), estado: str | None = None, tipo: str | None = None,
    desde: date | None = None, hasta: date | None = None,
    pagina: int = Query(1, ge=1), tamano: int = Query(30, ge=1, le=100),
    db: Session = Depends(get_db), actual: Usuario = Depends(requiere("facturacion.ver")),
):
    consulta = select(Comprobante).where(*en_sede(actual, Comprobante.sucursal_id)).order_by(Comprobante.id.desc())
    if q:
        patron = f"%{q.strip()}%"
        consulta = consulta.where(or_(Comprobante.cliente_nombre.ilike(patron),
                                      Comprobante.cliente_numero_documento.ilike(patron),
                                      Comprobante.serie.ilike(patron)))
    if estado:
        consulta = consulta.where(Comprobante.estado == estado)
    if tipo:
        consulta = consulta.where(Comprobante.tipo == tipo)
    if desde:
        consulta = consulta.where(Comprobante.fecha_emision >= desde)
    if hasta:
        consulta = consulta.where(Comprobante.fecha_emision <= hasta)
    items, total = paginar(db, consulta, pagina, tamano)
    return Pagina(items=items, total=total, pagina=pagina, tamano=tamano)


def _enviar(db: Session, comp: Comprobante, nube: svc.Nubefact) -> Comprobante:
    venta = db.get(Venta, comp.venta_id)
    try:
        datos = nube.emitir(svc.cuerpo_nubefact(db, comp, venta))
    except Exception as exc:  # noqa: BLE001 - red caída, tiempo de espera, etc.: queda en ERROR para reintentar
        datos = {"errors": f"No se pudo conectar con el proveedor: {exc}"}
    svc.aplicar_respuesta(comp, datos)
    db.commit()
    return comp


@router.post("/ventas/{venta_id}/comprobante", response_model=ComprobanteOut, status_code=201)
def emitir(venta_id: int, datos: EmitirIn, request: Request, db: Session = Depends(get_db),
           actual: Usuario = Depends(requiere("facturacion.emitir")), nube: svc.Nubefact = Depends(proveedor)):
    venta = db.scalar(select(Venta).where(Venta.id == venta_id).with_for_update())
    if venta is None:
        raise HTTPException(404, "Venta no encontrada")
    exigir_misma_sede(db, actual, venta.sucursal_id, "Esta venta")
    comp = svc.preparar(db, venta, datos.tipo, actual)
    registrar(db, request=request, usuario=actual, accion="EMITIR", entidad="comprobantes", entidad_id=comp.id,
              descripcion=f"{comp.numero_completo} de la venta {venta.codigo} por S/ {comp.total}")
    db.commit()  # el número queda reservado aunque el envío falle
    return _enviar(db, comp, nube)


@router.post("/comprobantes/{comprobante_id}/reintentar", response_model=ComprobanteOut)
def reintentar(comprobante_id: int, db: Session = Depends(get_db),
               actual: Usuario = Depends(requiere("facturacion.emitir")), nube: svc.Nubefact = Depends(proveedor)):
    comp = _obtener(db, actual, comprobante_id)
    if comp.estado != "ERROR":
        raise HTTPException(409, "Solo se reintentan comprobantes con error")
    return _enviar(db, comp, nube)


@router.post("/comprobantes/{comprobante_id}/consultar", response_model=ComprobanteOut)
def consultar(comprobante_id: int, db: Session = Depends(get_db),
              actual: Usuario = Depends(requiere("facturacion.ver")), nube: svc.Nubefact = Depends(proveedor)):
    comp = _obtener(db, actual, comprobante_id)
    if comp.estado not in ("PENDIENTE", "ACEPTADO"):
        raise HTTPException(409, "Este comprobante no se puede consultar")
    datos = nube.consultar(comp)
    if not datos.get("errors"):
        svc.aplicar_respuesta(comp, datos)
        db.commit()
    return comp


@router.post("/comprobantes/{comprobante_id}/anular", response_model=ComprobanteOut)
def anular(comprobante_id: int, datos: AnularComprobanteIn, request: Request, db: Session = Depends(get_db),
           actual: Usuario = Depends(requiere("facturacion.anular")), nube: svc.Nubefact = Depends(proveedor)):
    comp = _obtener(db, actual, comprobante_id)
    if comp.estado not in ("ACEPTADO", "PENDIENTE", "ERROR"):
        raise HTTPException(409, f"No se puede anular un comprobante {comp.estado.lower()}")
    if comp.estado != "ERROR":  # un comprobante con error nunca llegó a SUNAT: se anula solo localmente
        respuesta = nube.anular(comp, datos.motivo)
        if respuesta.get("errors"):
            raise HTTPException(502, f"El proveedor rechazó la anulación: {respuesta['errors']}")
    comp.estado = "ANULADO"
    comp.motivo_anulacion = datos.motivo
    registrar(db, request=request, usuario=actual, accion="ANULAR", entidad="comprobantes", entidad_id=comp.id,
              descripcion=f"{comp.numero_completo}: {datos.motivo}")
    db.commit()
    return comp
