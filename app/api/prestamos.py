from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.sedes import en_sede, exigir_misma_sede, sede_para_operar
from app.core.deps import requiere
from app.core.tiempo import ahora
from app.models import AvalPrestamo, Cliente, CuotaPrestamo, PagoPrestamo, Prestamo, ProductoPrestamo, Usuario
from app.schemas.comun import Pagina, paginar
from app.schemas.prestamo import (
    AnularPrestamoIn,
    CuotaOut,
    DecisionIn,
    DesembolsoIn,
    DeudaOut,
    FilaOut,
    PagoPrestamoIn,
    PagoPrestamoOut,
    PrestamoIn,
    PrestamoOut,
    PrestamoResumen,
    RechazoIn,
    SimulacionIn,
    SimulacionOut,
)
from app.services import caja as caja_svc
from app.services import pdf
from app.services import prestamos as svc
from app.services.amortizacion import cronograma, primera_fecha_sugerida, tcea_aproximada
from app.services.auditoria import registrar
from app.services.autorizacion import autorizar
from app.services.correlativos import siguiente
from app.services import eventos

router = APIRouter(prefix="/prestamos", tags=["Préstamos"])


def _obtener(db: Session, usuario: Usuario, prestamo_id: int, bloquear: bool = False) -> Prestamo:
    consulta = select(Prestamo).where(Prestamo.id == prestamo_id)
    if bloquear:
        consulta = consulta.with_for_update()
    p = db.scalar(consulta)
    if p is None:
        raise HTTPException(404, "Préstamo no encontrado")
    exigir_misma_sede(db, usuario, p.sucursal_id, "Este préstamo")
    return p


def _simular(datos: SimulacionIn) -> SimulacionOut:
    primera = datos.fecha_primera_cuota or primera_fecha_sugerida(ahora().date(), datos.frecuencia)
    filas = cronograma(datos.monto, datos.tasa_interes_mensual, datos.numero_cuotas, datos.frecuencia,
                       datos.metodo_calculo, primera)
    intereses = sum((f.interes for f in filas), Decimal("0"))
    return SimulacionOut(
        cuota=filas[0].monto,
        total_intereses=intereses,
        total_pagar=datos.monto + intereses,
        tcea=tcea_aproximada(datos.tasa_interes_mensual),
        cronograma=[FilaOut(**f.__dict__) for f in filas],
    )


def _salida(p: Prestamo) -> PrestamoOut:
    out = PrestamoOut.model_validate(p)
    out.tcea = tcea_aproximada(p.tasa_interes_mensual)
    hoy = ahora().date()
    if p.cuotas:
        d = svc.deuda(p, hoy)
        out.cronograma = [
            CuotaOut(
                numero=e.cuota.numero, fecha_vencimiento=e.cuota.fecha_vencimiento, capital=e.cuota.capital,
                interes=e.cuota.interes, monto=e.cuota.monto, saldo_despues=e.cuota.saldo_despues,
                pagado=e.cuota.pagado_capital + e.cuota.pagado_interes, estado=e.cuota.estado,
                fecha_pago=e.cuota.fecha_pago, dias_atraso=e.dias_atraso if e.vencida else 0, mora=e.mora,
                pendiente=e.total,
            )
            for e in d.cuotas
        ]
        if p.estado == "VIGENTE":
            out.deuda = DeudaOut(**{k: v for k, v in d.__dict__.items() if k != "cuotas"})
    elif p.estado in ("SOLICITADO", "APROBADO"):
        out.cronograma_propuesto = _simular(SimulacionIn(
            monto=p.monto, tasa_interes_mensual=p.tasa_interes_mensual, numero_cuotas=p.numero_cuotas,
            frecuencia=p.frecuencia, metodo_calculo=p.metodo_calculo)).cronograma
    return out


def _calificar(db: Session, cliente: Cliente) -> dict:
    ev = svc.evaluacion(db, cliente, ahora().date())
    cliente.calificacion = ev["calificacion"]
    return ev


# ---------------------------------------------------------------- consultas
@router.post("/simular", response_model=SimulacionOut)
def simular(datos: SimulacionIn, _: Usuario = Depends(requiere("prestamos.ver"))):
    return _simular(datos)


@router.get("/evaluacion/{cliente_id}")
def evaluar(cliente_id: int, db: Session = Depends(get_db), _: Usuario = Depends(requiere("prestamos.ver"))):
    cliente = db.get(Cliente, cliente_id)
    if cliente is None:
        raise HTTPException(404, "Cliente no encontrado")
    ev = _calificar(db, cliente)
    db.commit()
    return ev


@router.get("", response_model=Pagina[PrestamoResumen])
def listar(
    q: str | None = Query(None, max_length=100),
    estado: str | None = None,
    cliente_id: int | None = None,
    atrasados: bool = False,
    pagina: int = Query(1, ge=1),
    tamano: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    actual: Usuario = Depends(requiere("prestamos.ver")),
):
    hoy = ahora().date()
    consulta = (select(Prestamo).join(Cliente).where(*en_sede(actual, Prestamo.sucursal_id))
                .order_by(Prestamo.fecha_solicitud.desc(), Prestamo.id.desc()))
    if q:
        patron = f"%{q.strip()}%"
        consulta = consulta.where(or_(
            Prestamo.codigo.ilike(patron), Cliente.numero_documento.ilike(patron), Cliente.nombres.ilike(patron),
            Cliente.apellido_paterno.ilike(patron), Cliente.razon_social.ilike(patron)))
    if estado == "PENDIENTES":
        consulta = consulta.where(Prestamo.estado.in_(("SOLICITADO", "APROBADO")))
    elif estado:
        consulta = consulta.where(Prestamo.estado == estado)
    if cliente_id:
        consulta = consulta.where(Prestamo.cliente_id == cliente_id)
    if atrasados:
        consulta = consulta.where(Prestamo.estado == "VIGENTE", Prestamo.id.in_(
            select(CuotaPrestamo.prestamo_id).where(CuotaPrestamo.estado != "PAGADA",
                                                    CuotaPrestamo.fecha_vencimiento < hoy)))
    items, total = paginar(db, consulta, pagina, tamano)
    salida = []
    for p in items:
        r = PrestamoResumen.model_validate(p)
        if p.estado == "VIGENTE":
            r.dias_atraso = svc.deuda(p, hoy).dias_atraso
        salida.append(r)
    return Pagina(items=salida, total=total, pagina=pagina, tamano=tamano)


@router.get("/{prestamo_id}", response_model=PrestamoOut)
def obtener(prestamo_id: int, db: Session = Depends(get_db), actual: Usuario = Depends(requiere("prestamos.ver"))):
    return _salida(_obtener(db, actual, prestamo_id))


# ---------------------------------------------------------------- flujo de la solicitud
@router.post("", response_model=PrestamoOut, status_code=201)
def solicitar(datos: PrestamoIn, request: Request, db: Session = Depends(get_db),
              actual: Usuario = Depends(requiere("prestamos.crear"))):
    sede_id = sede_para_operar(actual)
    cliente = db.get(Cliente, datos.cliente_id)
    if cliente is None or not cliente.activo:
        raise HTTPException(400, "Cliente no encontrado o inactivo")
    if cliente.en_lista_negra:
        raise HTTPException(409, f"Cliente en lista negra: {cliente.motivo_lista_negra}")
    prod = db.get(ProductoPrestamo, datos.producto_id)
    if prod is None or not prod.activo:
        raise HTTPException(400, "Producto no encontrado o inactivo")
    if not prod.monto_minimo <= datos.monto <= prod.monto_maximo:
        raise HTTPException(400, f"El monto debe estar entre S/ {prod.monto_minimo} y S/ {prod.monto_maximo}")
    if datos.numero_cuotas > prod.cuotas_maximas:
        raise HTTPException(400, f"Máximo {prod.cuotas_maximas} cuotas para este producto")
    if datos.frecuencia not in prod.frecuencias.split(","):
        raise HTTPException(400, "Frecuencia de pago no permitida para este producto")
    if prod.requiere_aval and datos.tipo_garantia != "AVAL":
        raise HTTPException(400, "Este producto requiere aval")
    tasa = prod.tasa_interes_mensual
    if datos.tasa_interes_mensual is not None and datos.tasa_interes_mensual != tasa:
        if not actual.tiene_permiso("prestamos.aprobar"):
            raise HTTPException(403, "Solo quien aprueba préstamos puede cambiar la tasa del producto")
        tasa = datos.tasa_interes_mensual
    if cliente.limite_credito is not None:
        deuda_actual = Decimal(svc.evaluacion(db, cliente, ahora().date())["deuda_prestamos"])
        if deuda_actual + datos.monto > cliente.limite_credito:
            raise HTTPException(400, f"Supera el límite de crédito del cliente (disponible "
                                     f"S/ {max(Decimal(0), cliente.limite_credito - deuda_actual)})")

    sim = _simular(SimulacionIn(monto=datos.monto, tasa_interes_mensual=tasa, numero_cuotas=datos.numero_cuotas,
                                frecuencia=datos.frecuencia, metodo_calculo=prod.metodo_calculo))
    p = Prestamo(
        codigo=siguiente(db, sede_id, "PRESTAMO"),
        sucursal_id=sede_id,
        cliente_id=cliente.id,
        producto_id=prod.id,
        usuario_id=actual.id,
        monto=datos.monto,
        tasa_interes_mensual=tasa,
        metodo_calculo=prod.metodo_calculo,
        frecuencia=datos.frecuencia,
        numero_cuotas=datos.numero_cuotas,
        tasa_mora_diaria=prod.tasa_mora_diaria,
        dias_gracia_mora=prod.dias_gracia_mora,
        cuota_referencial=sim.cuota,
        total_intereses=sim.total_intereses,
        proposito=datos.proposito,
        tipo_garantia=datos.tipo_garantia,
        descripcion_garantia=datos.descripcion_garantia,
        valor_garantia=datos.valor_garantia,
        ingreso_mensual=datos.ingreso_mensual,
        gastos_mensuales=datos.gastos_mensuales,
        observaciones_evaluacion=datos.observaciones_evaluacion,
        saldo_capital=datos.monto,
        avales=[AvalPrestamo(**a.model_dump()) for a in datos.avales] if datos.tipo_garantia == "AVAL" else [],
    )
    db.add(p)
    db.flush()
    registrar(db, request=request, usuario=actual, accion="SOLICITAR", entidad="prestamos", entidad_id=p.id,
              descripcion=f"{p.codigo}: S/ {p.monto} en {p.numero_cuotas} cuotas {p.frecuencia.lower()}es "
                          f"para {cliente.nombre_completo}")
    eventos.aviso(db, "Nueva solicitud de préstamo", f"{p.codigo} · {cliente.nombre_completo} · S/ {p.monto}",
                  enlace=f"/prestamos/{p.id}", permiso="prestamos.aprobar", sucursal_id=p.sucursal_id,
                  excluir_usuario=actual.id)
    db.commit()
    db.refresh(p)
    return _salida(p)


@router.post("/{prestamo_id}/aprobar", response_model=PrestamoOut)
def aprobar(prestamo_id: int, datos: DecisionIn, request: Request, db: Session = Depends(get_db),
            actual: Usuario = Depends(requiere("prestamos.aprobar"))):
    p = _obtener(db, actual, prestamo_id, bloquear=True)
    if p.estado != "SOLICITADO":
        raise HTTPException(409, f"Solo se aprueban solicitudes pendientes (estado actual: {p.estado})")
    if p.cliente.en_lista_negra:
        raise HTTPException(409, "El cliente fue agregado a la lista negra")
    p.estado = "APROBADO"
    p.aprobado_por_id = actual.id
    p.fecha_aprobacion = ahora()
    registrar(db, request=request, usuario=actual, accion="APROBAR", entidad="prestamos", entidad_id=p.id,
              descripcion=f"{p.codigo}" + (f": {datos.observacion}" if datos.observacion else ""))
    if p.usuario_id != actual.id:
        eventos.aviso(db, "Préstamo aprobado", f"{p.codigo} · {p.cliente.nombre_completo}: listo para desembolsar",
                      nivel="exito", enlace=f"/prestamos/{p.id}", usuario_id=p.usuario_id)
    db.commit()
    return _salida(p)


@router.post("/{prestamo_id}/rechazar", response_model=PrestamoOut)
def rechazar(prestamo_id: int, datos: RechazoIn, request: Request, db: Session = Depends(get_db),
             actual: Usuario = Depends(requiere("prestamos.aprobar"))):
    p = _obtener(db, actual, prestamo_id, bloquear=True)
    if p.estado not in ("SOLICITADO", "APROBADO"):
        raise HTTPException(409, f"No se puede rechazar un préstamo en estado {p.estado}")
    p.estado = "RECHAZADO"
    p.motivo_rechazo = datos.motivo
    p.aprobado_por_id = actual.id
    p.fecha_aprobacion = ahora()
    p.saldo_capital = Decimal("0")
    registrar(db, request=request, usuario=actual, accion="RECHAZAR", entidad="prestamos", entidad_id=p.id,
              descripcion=f"{p.codigo}: {datos.motivo}")
    if p.usuario_id != actual.id:
        eventos.aviso(db, "Préstamo rechazado", f"{p.codigo} · {p.cliente.nombre_completo}: {datos.motivo}",
                      nivel="alerta", enlace=f"/prestamos/{p.id}", usuario_id=p.usuario_id)
    db.commit()
    return _salida(p)


@router.post("/{prestamo_id}/desembolsar", response_model=PrestamoOut)
def desembolsar(prestamo_id: int, datos: DesembolsoIn, request: Request, db: Session = Depends(get_db),
                actual: Usuario = Depends(requiere("prestamos.desembolsar"))):
    p = _obtener(db, actual, prestamo_id, bloquear=True)
    if p.estado != "APROBADO":
        raise HTTPException(409, "Solo se desembolsan préstamos aprobados")
    sesion = caja_svc.exigir_caja(db, actual)
    metodo = caja_svc.validar_metodo(db, datos.metodo_pago, datos.referencia)
    if metodo.es_efectivo:
        disponible = Decimal(caja_svc.resumen(db, sesion)["efectivo_esperado"])
        if p.monto > disponible:
            raise HTTPException(400, f"Efectivo insuficiente en caja (disponible S/ {disponible})")
    hoy = ahora().date()
    primera = datos.fecha_primera_cuota or primera_fecha_sugerida(hoy, p.frecuencia)
    if primera <= hoy:
        raise HTTPException(400, "La primera cuota debe vencer después de hoy")
    if (primera - hoy).days > 60:
        raise HTTPException(400, "La primera cuota no puede vencer en más de 60 días")
    filas = cronograma(p.monto, p.tasa_interes_mensual, p.numero_cuotas, p.frecuencia, p.metodo_calculo, primera)
    p.cuotas = [CuotaPrestamo(**f.__dict__) for f in filas]
    p.cuota_referencial = filas[0].monto
    p.total_intereses = sum((f.interes for f in filas), Decimal("0"))
    p.estado = "VIGENTE"
    p.fecha_desembolso = hoy
    p.desembolsado_por_id = actual.id
    p.metodo_desembolso = metodo.codigo
    p.saldo_capital = p.monto
    db.flush()
    caja_svc.registrar(db, sesion=sesion, usuario=actual, tipo="EGRESO", concepto="DESEMBOLSO_PRESTAMO",
                       descripcion=f"Préstamo {p.codigo} - {p.cliente.nombre_completo}", monto=p.monto,
                       metodo_pago=metodo.codigo, referencia=datos.referencia)
    registrar(db, request=request, usuario=actual, accion="DESEMBOLSAR", entidad="prestamos", entidad_id=p.id,
              descripcion=f"{p.codigo}: S/ {p.monto}, primera cuota {primera.isoformat()}")
    db.commit()
    db.refresh(p)
    return _salida(p)


# ---------------------------------------------------------------- cobranza
@router.post("/{prestamo_id}/pagos", response_model=PagoPrestamoOut, status_code=201)
def pagar(prestamo_id: int, datos: PagoPrestamoIn, request: Request, db: Session = Depends(get_db),
          actual: Usuario = Depends(requiere("prestamos.pagar"))):
    p = _obtener(db, actual, prestamo_id, bloquear=True)
    if p.estado != "VIGENTE":
        raise HTTPException(409, f"No se puede pagar un préstamo en estado {p.estado}")
    sesion = caja_svc.exigir_caja(db, actual)
    metodo = caja_svc.validar_metodo(db, datos.metodo_pago, datos.referencia)
    hoy = ahora().date()
    d = svc.deuda(p, hoy)

    autorizador = None
    descuento = Decimal("0")
    if datos.descuento_mora > 0:
        if datos.descuento_mora > d.mora:
            raise HTTPException(400, f"El descuento supera la mora pendiente (S/ {d.mora})")
        autorizador = autorizar(db, request, actual, datos.autorizacion, "prestamos.descuento",
                                operacion="PRESTAMO_PAGO", referencia_id=p.id, monto=datos.descuento_mora)
        descuento = svc.condonar_mora(d, datos.descuento_mora)
        d = svc.deuda(p, hoy)  # recalcula con la mora condonada

    if datos.tipo == "CANCELACION":
        ap = svc.aplicar_cancelacion(p, d, hoy)
    else:
        if datos.monto > d.total_pendiente:
            raise HTTPException(400, f"El monto supera la deuda total (S/ {d.total_pendiente}). "
                                     "Para liquidar el préstamo use cancelación anticipada.")
        ap = svc.aplicar_pago(p, d, datos.monto, hoy)
    ap.descuento_mora = descuento
    total = ap.mora + ap.interes + ap.capital
    p.saldo_capital = svc.saldo_capital(p)
    if all(c.estado == "PAGADA" for c in p.cuotas):
        p.estado = "CANCELADO"
        p.fecha_cierre = ahora()

    pago = PagoPrestamo(
        codigo=siguiente(db, p.sucursal_id, "PAGO_PRESTAMO"),
        prestamo_id=p.id, sesion_caja_id=sesion.id, usuario_id=actual.id, tipo=datos.tipo, total=total,
        aplicado_mora=ap.mora, aplicado_interes=ap.interes, aplicado_capital=ap.capital,
        descuento_mora=descuento, interes_no_devengado=ap.interes_no_devengado,
        saldo_capital_despues=p.saldo_capital, detalle=ap.detalle, metodo_pago=metodo.codigo,
        referencia=datos.referencia, motivo_descuento=datos.motivo_descuento if descuento else None,
        autorizado_por_id=autorizador.id if autorizador else None,
    )
    db.add(pago)
    db.flush()
    if total > 0:
        caja_svc.registrar(db, sesion=sesion, usuario=actual, tipo="INGRESO", concepto="PAGO_PRESTAMO",
                           descripcion=f"{'Cancelación' if datos.tipo == 'CANCELACION' else 'Cuota'} {p.codigo} - "
                                       f"{p.cliente.nombre_completo}",
                           monto=total, metodo_pago=metodo.codigo, referencia=datos.referencia)
    texto = f"{pago.codigo} {datos.tipo} de {p.codigo}: S/ {total}"
    if descuento:
        texto += f" (mora condonada S/ {descuento} autorizada por {autorizador.username}: {datos.motivo_descuento})"
    registrar(db, request=request, usuario=actual, accion=f"PAGO_{datos.tipo}", entidad="prestamos",
              entidad_id=p.id, descripcion=texto)
    _calificar(db, p.cliente)
    db.commit()
    db.refresh(pago)
    return pago


@router.post("/{prestamo_id}/anular", response_model=PrestamoOut)
def anular(prestamo_id: int, datos: AnularPrestamoIn, request: Request, db: Session = Depends(get_db),
           actual: Usuario = Depends(requiere("prestamos.anular"))):
    p = _obtener(db, actual, prestamo_id, bloquear=True)
    if p.estado not in ("SOLICITADO", "APROBADO", "VIGENTE"):
        raise HTTPException(409, f"No se puede anular un préstamo en estado {p.estado}")
    if p.pagos:
        raise HTTPException(409, "No se puede anular: el préstamo ya tiene pagos")
    if p.estado == "VIGENTE":
        sesion = caja_svc.exigir_caja(db, actual)
        caja_svc.registrar(db, sesion=sesion, usuario=actual, tipo="INGRESO", concepto="ANULACION_PRESTAMO",
                           descripcion=f"Anulación {p.codigo}: {datos.motivo}", monto=p.monto,
                           metodo_pago=p.metodo_desembolso or "EFECTIVO")
    p.estado = "ANULADO"
    p.motivo_anulacion = datos.motivo
    p.fecha_cierre = ahora()
    p.saldo_capital = Decimal("0")
    registrar(db, request=request, usuario=actual, accion="ANULAR", entidad="prestamos", entidad_id=p.id,
              descripcion=f"{p.codigo}: {datos.motivo}")
    db.commit()
    return _salida(p)


# ---------------------------------------------------------------- impresión
def _pdf(contenido: bytes, nombre: str) -> Response:
    return Response(contenido, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{nombre}"'})


@router.get("/{prestamo_id}/contrato.pdf")
def contrato(prestamo_id: int, db: Session = Depends(get_db), actual: Usuario = Depends(requiere("prestamos.ver"))):
    p = _obtener(db, actual, prestamo_id)
    if p.estado not in ("VIGENTE", "CANCELADO"):
        raise HTTPException(409, "El contrato se emite al desembolsar")
    return _pdf(pdf.contrato_prestamo(db, p), f"contrato-{p.codigo}.pdf")


@router.get("/{prestamo_id}/declaracion-jurada.pdf")
def declaracion_jurada(prestamo_id: int, db: Session = Depends(get_db),
                       actual: Usuario = Depends(requiere("prestamos.ver"))):
    p = _obtener(db, actual, prestamo_id)
    if p.estado not in ("VIGENTE", "CANCELADO"):
        raise HTTPException(409, "La declaración jurada se emite con el contrato, al desembolsar")
    return _pdf(pdf.declaracion_jurada_prestamo(db, p), f"declaracion-jurada-{p.codigo}.pdf")


@router.get("/{prestamo_id}/cronograma.pdf")
def cronograma_pdf(prestamo_id: int, db: Session = Depends(get_db), actual: Usuario = Depends(requiere("prestamos.ver"))):
    p = _obtener(db, actual, prestamo_id)
    return _pdf(pdf.cronograma_prestamo(db, p, _salida(p)), f"cronograma-{p.codigo}.pdf")


@router.get("/pagos/{pago_id}/ticket.pdf")
def ticket(pago_id: int, db: Session = Depends(get_db), actual: Usuario = Depends(requiere("prestamos.ver"))):
    pago = db.get(PagoPrestamo, pago_id)
    if pago is None:
        raise HTTPException(404, "Pago no encontrado")
    exigir_misma_sede(db, actual, pago.prestamo.sucursal_id, "Este pago")
    return _pdf(pdf.ticket_pago_prestamo(db, pago, svc.deuda(pago.prestamo, ahora().date())),
                f"ticket-{pago.codigo}.pdf")

