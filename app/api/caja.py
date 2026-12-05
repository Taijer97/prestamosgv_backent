from datetime import date, datetime, time
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.sedes import en_sede, exigir_misma_sede, sede_para_operar
from app.core.deps import requiere, usuario_actual
from app.core.tiempo import ahora
from app.models import CajaSesion, MetodoPago, Usuario
from app.schemas.caja import (
    AbrirCajaIn,
    CerrarCajaIn,
    MetodoPagoOut,
    MovimientoIn,
    MovimientoOut,
    SesionDetalle,
    SesionOut,
)
from app.schemas.comun import Pagina, paginar
from app.services import caja as svc
from app.services import pdf
from app.services.auditoria import registrar
from app.services import eventos

router = APIRouter(prefix="/caja", tags=["Caja"])


def _detalle(db: Session, s: CajaSesion) -> SesionDetalle:
    base = SesionOut.model_validate(s).model_dump()
    return SesionDetalle(
        **base,
        detalle_arqueo=s.detalle_arqueo,
        arqueo_metodos=s.arqueo_metodos,
        movimientos=[MovimientoOut.model_validate(m) for m in s.movimientos],
        resumen=s.resumen_cierre if s.estado == "CERRADA" and s.resumen_cierre else svc.resumen(db, s),
    )


def _obtener(db: Session, sesion_id: int, usuario: Usuario) -> CajaSesion:
    s = db.get(CajaSesion, sesion_id)
    if s is None:
        raise HTTPException(404, "Sesión de caja no encontrada")
    if s.usuario_id != usuario.id:
        if not usuario.tiene_permiso("caja.ver_todas"):
            raise HTTPException(403, "Solo puede ver sus propias cajas")
        exigir_misma_sede(db, usuario, s.sucursal_id, "Esta caja")
    return s


@router.get("/metodos-pago", response_model=list[MetodoPagoOut])
def metodos(db: Session = Depends(get_db), _: Usuario = Depends(usuario_actual)):
    return list(db.scalars(select(MetodoPago).where(MetodoPago.activo.is_(True)).order_by(MetodoPago.orden)))


@router.get("/actual", response_model=SesionDetalle | None)
def actual(db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)):
    s = svc.sesion_abierta(db, usuario)
    return _detalle(db, s) if s else None


@router.post("/abrir", response_model=SesionDetalle, status_code=201)
def abrir(datos: AbrirCajaIn, request: Request, db: Session = Depends(get_db),
          usuario: Usuario = Depends(requiere("caja.operar"))):
    sede_id = sede_para_operar(usuario)
    abierta = svc.sesion_abierta(db, usuario)
    if abierta:
        raise HTTPException(409, "Ya tiene una caja abierta" + (
            f" en la sede {abierta.sucursal.nombre}" if abierta.sucursal_id != sede_id else ""))
    s = CajaSesion(sucursal_id=sede_id, usuario_id=usuario.id, monto_apertura=datos.monto_apertura)
    db.add(s)
    db.flush()
    registrar(db, request=request, usuario=usuario, accion="ABRIR_CAJA", entidad="caja", entidad_id=s.id,
              descripcion=f"Apertura con S/ {datos.monto_apertura}")
    db.commit()
    db.refresh(s)
    return _detalle(db, s)


@router.post("/movimientos", response_model=MovimientoOut, status_code=201)
def movimiento(datos: MovimientoIn, request: Request, db: Session = Depends(get_db),
               usuario: Usuario = Depends(requiere("caja.movimientos"))):
    s = svc.exigir_caja(db, usuario)
    svc.validar_metodo(db, datos.metodo_pago, datos.referencia)
    if datos.tipo == "EGRESO" and db.get(MetodoPago, datos.metodo_pago).es_efectivo:
        disponible = Decimal(svc.resumen(db, s)["efectivo_esperado"])
        if datos.monto > disponible:
            raise HTTPException(400, f"Efectivo insuficiente en caja (disponible S/ {disponible})")
    m = svc.registrar(db, sesion=s, usuario=usuario, tipo=datos.tipo,
                      concepto="INGRESO_MANUAL" if datos.tipo == "INGRESO" else "EGRESO_MANUAL",
                      descripcion=datos.descripcion, monto=datos.monto, metodo_pago=datos.metodo_pago,
                      referencia=datos.referencia)
    registrar(db, request=request, usuario=usuario, accion=datos.tipo, entidad="caja", entidad_id=s.id,
              descripcion=f"S/ {datos.monto} - {datos.descripcion}")
    db.commit()
    return m


@router.post("/cerrar", response_model=SesionDetalle)
def cerrar(datos: CerrarCajaIn, request: Request, db: Session = Depends(get_db),
           usuario: Usuario = Depends(requiere("caja.operar"))):
    s = svc.sesion_abierta(db, usuario, bloquear=True)
    if s is None:
        raise HTTPException(409, "No tiene una caja abierta")
    resumen = svc.resumen(db, s)
    esperado = Decimal(resumen["efectivo_esperado"])

    # Cuadre de cada medio distinto al efectivo (Yape, Plin, transferencias, tarjeta…)
    otros = {m["metodo"]: m for m in resumen["por_metodo"] if not m["es_efectivo"]}
    desconocidos = set(datos.conteo_metodos) - set(otros)
    if desconocidos:
        raise HTTPException(400, f"No hubo movimientos con: {', '.join(sorted(desconocidos))}")
    faltantes = [m["nombre"] for c, m in otros.items() if c not in datos.conteo_metodos]
    if faltantes:
        raise HTTPException(400, f"Indique lo recibido por: {', '.join(faltantes)}")
    ids_por_metodo: dict[str, set[int]] = {}
    for mov in s.movimientos:
        ids_por_metodo.setdefault(mov.metodo_pago, set()).add(mov.id)
    arqueo = {}
    for codigo, m in otros.items():
        conteo = datos.conteo_metodos[codigo]
        verificados = sorted(set(conteo.verificados) & ids_por_metodo.get(codigo, set()))
        esperado_m = Decimal(m["neto"])
        arqueo[codigo] = {"nombre": m["nombre"], "esperado": str(esperado_m), "contado": str(conteo.contado),
                          "diferencia": str(conteo.contado - esperado_m), "verificados": verificados,
                          "operaciones": len(ids_por_metodo.get(codigo, set()))}
    diferencia_otros = sum((Decimal(a["diferencia"]) for a in arqueo.values()), Decimal("0"))

    s.estado = "CERRADA"
    s.fecha_cierre = ahora()
    s.efectivo_esperado = esperado
    s.efectivo_contado = datos.efectivo_contado
    s.diferencia = datos.efectivo_contado - esperado
    s.detalle_arqueo = datos.detalle_arqueo
    s.resumen_cierre = resumen
    s.observaciones_cierre = datos.observaciones
    s.arqueo_metodos = arqueo or None
    s.diferencia_total = s.diferencia + diferencia_otros
    detalle_otros = "; ".join(f"{a['nombre']} esperado S/ {a['esperado']}, recibido S/ {a['contado']}"
                              for a in arqueo.values())
    registrar(db, request=request, usuario=usuario, accion="CERRAR_CAJA", entidad="caja", entidad_id=s.id,
              descripcion=(f"Efectivo: esperado S/ {esperado}, contado S/ {datos.efectivo_contado}. "
                           + (detalle_otros + ". " if detalle_otros else "")
                           + f"Diferencia total S/ {s.diferencia_total}")[:300])
    if s.diferencia_total != 0:
        tipo = "faltante" if s.diferencia_total < 0 else "sobrante"
        eventos.aviso(db, "Caja cerrada con diferencia",
                      f"{usuario.nombre_completo}: {tipo} de S/ {abs(s.diferencia_total)}", nivel="alerta",
                      enlace="/caja", permiso="caja.ver_todas", sucursal_id=s.sucursal_id, excluir_usuario=usuario.id)
    db.commit()
    return _detalle(db, s)


@router.get("/sesiones", response_model=Pagina[SesionOut])
def sesiones(
    usuario_id: int | None = None,
    estado: str | None = None,
    desde: date | None = None,
    hasta: date | None = None,
    pagina: int = Query(1, ge=1),
    tamano: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    usuario: Usuario = Depends(usuario_actual),
):
    consulta = select(CajaSesion).order_by(CajaSesion.fecha_apertura.desc())
    if not usuario.tiene_permiso("caja.ver_todas"):  # sus propias cajas, de cualquier sede
        consulta = consulta.where(CajaSesion.usuario_id == usuario.id)
    else:
        consulta = consulta.where(*en_sede(usuario, CajaSesion.sucursal_id))
        if usuario_id:
            consulta = consulta.where(CajaSesion.usuario_id == usuario_id)
    if estado:
        consulta = consulta.where(CajaSesion.estado == estado)
    if desde:
        consulta = consulta.where(CajaSesion.fecha_apertura >= datetime.combine(desde, time.min))
    if hasta:
        consulta = consulta.where(CajaSesion.fecha_apertura <= datetime.combine(hasta, time.max))
    items, total = paginar(db, consulta, pagina, tamano)
    return Pagina(items=items, total=total, pagina=pagina, tamano=tamano)


@router.get("/sesiones/{sesion_id}", response_model=SesionDetalle)
def detalle(sesion_id: int, db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)):
    return _detalle(db, _obtener(db, sesion_id, usuario))


@router.get("/sesiones/{sesion_id}/reporte.pdf")
def reporte(sesion_id: int, db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)):
    s = _obtener(db, sesion_id, usuario)
    contenido = pdf.reporte_caja(db, s, _detalle(db, s).resumen)
    return Response(contenido, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="caja-{s.id}.pdf"'})
