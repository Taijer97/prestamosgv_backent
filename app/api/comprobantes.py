from datetime import date
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import requiere
from app.core.sedes import en_sede, exigir_misma_sede
from app.models import Comprobante, Usuario, Venta
from app.schemas.comun import Esquema, Pagina, paginar
from app.services import facturacion as svc
from app.services import pdf as pdf_svc
from app.services.auditoria import registrar

router = APIRouter(tags=["Facturación electrónica"])


# Cliente del servicio web de SUNAT, inyectable (los tests lo reemplazan por uno simulado)
def proveedor() -> svc.Proveedor:
    return svc.cliente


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
    enlace_pdf: str | None  # solo comprobantes antiguos (Nubefact)
    tiene_xml: bool
    codigo_hash: str | None
    intentos: int
    motivo_anulacion: str | None
    comprobante_ref_id: int | None
    referencia_numero: str | None
    motivo_codigo: str | None
    resumen_id: str | None
    ticket: str | None


class EmitirIn(BaseModel):
    tipo: Literal["BOLETA", "FACTURA"]


class AnularComprobanteIn(BaseModel):
    motivo: str = Field(min_length=5, max_length=100)


class NotaCreditoIn(BaseModel):
    motivo_codigo: Literal["01", "02", "06"]
    motivo: str = Field(min_length=5, max_length=250)


def _obtener(db: Session, usuario: Usuario, comprobante_id: int) -> Comprobante:
    c = db.get(Comprobante, comprobante_id)
    if c is None:
        raise HTTPException(404, "Comprobante no encontrado")
    exigir_misma_sede(db, usuario, c.sucursal_id, "Este comprobante")
    return c


@router.get("/comprobantes/estado")
def estado(db: Session = Depends(get_db), actual: Usuario = Depends(requiere("facturacion.ver"))):
    falta = svc.faltantes(db)
    return {"activa": svc.activa(db), "proveedor_configurado": not falta, "faltantes": falta,
            "modo": svc.configuracion(db).modo, "motivos_nota": svc.MOTIVOS_NOTA}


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


def _enviar(db: Session, comp: Comprobante, prov: svc.Proveedor) -> Comprobante:
    svc.enviar(db, comp, prov)
    db.commit()
    return comp


@router.post("/ventas/{venta_id}/comprobante", response_model=ComprobanteOut, status_code=201)
def emitir(venta_id: int, datos: EmitirIn, request: Request, db: Session = Depends(get_db),
           actual: Usuario = Depends(requiere("facturacion.emitir")), prov: svc.Proveedor = Depends(proveedor)):
    venta = db.scalar(select(Venta).where(Venta.id == venta_id).with_for_update())
    if venta is None:
        raise HTTPException(404, "Venta no encontrada")
    exigir_misma_sede(db, actual, venta.sucursal_id, "Esta venta")
    comp = svc.preparar(db, venta, datos.tipo, actual)
    registrar(db, request=request, usuario=actual, accion="EMITIR", entidad="comprobantes", entidad_id=comp.id,
              descripcion=f"{comp.numero_completo} de la venta {venta.codigo} por S/ {comp.total}")
    db.commit()  # el número queda reservado aunque el envío falle
    return _enviar(db, comp, prov)


@router.post("/comprobantes/{comprobante_id}/reintentar", response_model=ComprobanteOut)
def reintentar(comprobante_id: int, db: Session = Depends(get_db),
               actual: Usuario = Depends(requiere("facturacion.emitir")), prov: svc.Proveedor = Depends(proveedor)):
    comp = _obtener(db, actual, comprobante_id)
    if comp.estado != "ERROR":
        raise HTTPException(409, "Solo se reintentan comprobantes con error")
    return _enviar(db, comp, prov)


@router.post("/comprobantes/{comprobante_id}/consultar", response_model=ComprobanteOut)
def consultar(comprobante_id: int, db: Session = Depends(get_db),
              actual: Usuario = Depends(requiere("facturacion.ver")), prov: svc.Proveedor = Depends(proveedor)):
    comp = _obtener(db, actual, comprobante_id)
    svc.consultar(db, comp, prov)
    db.commit()
    return comp


@router.post("/comprobantes/{comprobante_id}/anular", response_model=ComprobanteOut)
def anular(comprobante_id: int, datos: AnularComprobanteIn, request: Request, db: Session = Depends(get_db),
           actual: Usuario = Depends(requiere("facturacion.anular")), prov: svc.Proveedor = Depends(proveedor)):
    comp = _obtener(db, actual, comprobante_id)
    svc.anular(db, comp, datos.motivo, prov)
    registrar(db, request=request, usuario=actual, accion="ANULAR", entidad="comprobantes", entidad_id=comp.id,
              descripcion=f"{comp.numero_completo}: {datos.motivo}" + (f" ({comp.resumen_id})" if comp.resumen_id else ""))
    db.commit()
    return comp


@router.post("/comprobantes/{comprobante_id}/nota-credito", response_model=ComprobanteOut, status_code=201)
def nota_credito(comprobante_id: int, datos: NotaCreditoIn, request: Request, db: Session = Depends(get_db),
                 actual: Usuario = Depends(requiere("facturacion.anular")), prov: svc.Proveedor = Depends(proveedor)):
    original = _obtener(db, actual, comprobante_id)
    nota = svc.preparar_nota(db, original, datos.motivo_codigo, datos.motivo, actual)
    registrar(db, request=request, usuario=actual, accion="EMITIR", entidad="comprobantes", entidad_id=nota.id,
              descripcion=f"Nota de crédito {nota.numero_completo} de {original.numero_completo}: {datos.motivo}")
    db.commit()
    return _enviar(db, nota, prov)


@router.get("/comprobantes/{comprobante_id}/pdf")
def pdf(comprobante_id: int, db: Session = Depends(get_db), actual: Usuario = Depends(requiere("facturacion.ver"))):
    comp = _obtener(db, actual, comprobante_id)
    return Response(pdf_svc.comprobante_electronico(db, comp), media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{comp.numero_completo}.pdf"'})


@router.get("/comprobantes/{comprobante_id}/xml")
def xml(comprobante_id: int, db: Session = Depends(get_db), actual: Usuario = Depends(requiere("facturacion.ver"))):
    comp = _obtener(db, actual, comprobante_id)
    if not comp.xml:
        raise HTTPException(404, "Este comprobante no tiene XML guardado")
    return Response(comp.xml, media_type="application/xml",
                    headers={"Content-Disposition": f'attachment; filename="{svc.nombre_archivo(db, comp)}.xml"'})


@router.get("/comprobantes/{comprobante_id}/cdr")
def cdr(comprobante_id: int, db: Session = Depends(get_db), actual: Usuario = Depends(requiere("facturacion.ver"))):
    comp = _obtener(db, actual, comprobante_id)
    if not comp.cdr:
        raise HTTPException(404, "SUNAT aún no entregó la constancia de recepción (CDR) de este comprobante")
    return Response(comp.cdr, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="R-{svc.nombre_archivo(db, comp)}.zip"'})
