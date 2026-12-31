from datetime import date, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import requiere
from app.core.sedes import en_sede, exigir_misma_sede, sede_para_operar
from app.core.tiempo import ahora
from app.models import (
    ArticuloEmpeno,
    ArticuloFoto,
    Categoria,
    Cliente,
    Empeno,
    EntregaEmpeno,
    Gasto,
    PagoEmpeno,
    Parametro,
    Usuario,
)
from app.schemas.comun import Mensaje, Pagina, paginar
from app.schemas.empeno import (
    AnularIn,
    Autorizacion,
    EmpenoIn,
    EmpenoOut,
    EmpenoResumen,
    EntregaIn,
    FotoOut,
    LiquidacionOut,
    PagoIn,
    PagoOut,
)
from app.services import archivos, eventos, pdf
from app.services import caja as caja_svc
from app.services.auditoria import registrar
from app.services.autorizacion import autorizar
from app.services.calculo import monto_maximo
from app.services.correlativos import siguiente
from app.services.empenos import liquidacion, sincronizar_estados
from app.services import parametros

router = APIRouter(prefix="/empenos", tags=["Empeños"])

SUBCARPETA = "articulos"
MAX_FOTOS = 6
ACTIVOS = ("VIGENTE", "VENCIDO")


def _param(db: Session, clave: str, defecto: str) -> str:
    return parametros.valor(db, clave, defecto)


def _obtener(db: Session, usuario: Usuario, empeno_id: int, bloquear: bool = False) -> Empeno:
    consulta = select(Empeno).where(Empeno.id == empeno_id)
    if bloquear:
        consulta = consulta.with_for_update()
    e = db.scalar(consulta)
    if e is None:
        raise HTTPException(404, "Empeño no encontrado")
    exigir_misma_sede(db, usuario, e.sucursal_id, "Este empeño")
    return e


def _salida(e: Empeno) -> EmpenoOut:
    salida = EmpenoOut.model_validate(e)
    if e.estado in ACTIVOS:
        salida.liquidacion = LiquidacionOut(**liquidacion(e).__dict__)
    return salida


def _autorizador(db: Session, request: Request, actual: Usuario, aut: Autorizacion | None, empeno: Empeno,
                 descuento: Decimal) -> Usuario:
    return autorizar(db, request, actual, aut, "empenos.descuento", operacion="EMPENO_PAGO",
                     referencia_id=empeno.id, monto=descuento)


# ---------------------------------------------------------------- consultas
@router.get("", response_model=Pagina[EmpenoResumen])
def listar(
    q: str | None = Query(None, max_length=100),
    estado: str | None = None,
    cliente_id: int | None = None,
    vence_hasta: date | None = None,
    pagina: int = Query(1, ge=1),
    tamano: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    actual: Usuario = Depends(requiere("empenos.ver")),
):
    sincronizar_estados(db)
    consulta = (select(Empeno).join(Cliente).where(*en_sede(actual, Empeno.sucursal_id))
                .order_by(Empeno.fecha.desc(), Empeno.id.desc()))
    if q:
        patron = f"%{q.strip()}%"
        consulta = consulta.where(
            or_(
                Empeno.codigo.ilike(patron),
                Cliente.numero_documento.ilike(patron),
                Cliente.nombres.ilike(patron),
                Cliente.apellido_paterno.ilike(patron),
                Cliente.razon_social.ilike(patron),
                Empeno.id.in_(
                    select(ArticuloEmpeno.empeno_id).where(
                        or_(ArticuloEmpeno.descripcion.ilike(patron), ArticuloEmpeno.serie.ilike(patron))
                    )
                ),
            )
        )
    if estado == "ACTIVOS":
        consulta = consulta.where(Empeno.estado.in_(ACTIVOS))
    elif estado:
        consulta = consulta.where(Empeno.estado == estado)
    if cliente_id:
        consulta = consulta.where(Empeno.cliente_id == cliente_id)
    if vence_hasta:
        consulta = consulta.where(Empeno.fecha_vencimiento <= vence_hasta, Empeno.estado.in_(ACTIVOS))
        consulta = consulta.order_by(None).order_by(Empeno.fecha_vencimiento)
    items, total = paginar(db, consulta, pagina, tamano)
    return Pagina(items=items, total=total, pagina=pagina, tamano=tamano)


@router.get("/{empeno_id}", response_model=EmpenoOut)
def obtener(empeno_id: int, db: Session = Depends(get_db), actual: Usuario = Depends(requiere("empenos.ver"))):
    sincronizar_estados(db)
    return _salida(_obtener(db, actual, empeno_id))


@router.get("/{empeno_id}/liquidacion", response_model=LiquidacionOut)
def ver_liquidacion(empeno_id: int, fecha: date | None = None, db: Session = Depends(get_db),
                    actual: Usuario = Depends(requiere("empenos.ver"))):
    e = _obtener(db, actual, empeno_id)
    if e.estado not in ACTIVOS:
        raise HTTPException(400, f"El empeño está {e.estado.lower()}")
    if fecha and fecha < e.fecha_inicio:
        raise HTTPException(400, "La fecha no puede ser anterior al inicio del periodo")
    return LiquidacionOut(**liquidacion(e, fecha).__dict__)


# ---------------------------------------------------------------- registro
@router.post("", response_model=EmpenoOut, status_code=201)
def crear(datos: EmpenoIn, request: Request, db: Session = Depends(get_db),
          actual: Usuario = Depends(requiere("empenos.crear"))):
    sede_id = sede_para_operar(actual)
    cliente = db.get(Cliente, datos.cliente_id)
    if cliente is None or not cliente.activo:
        raise HTTPException(400, "Cliente no encontrado o inactivo")
    if cliente.en_lista_negra and _param(db, "empeno_bloquear_lista_negra", "true") == "true":
        raise HTTPException(409, f"Cliente en lista negra: {cliente.motivo_lista_negra}")

    ids = {a.categoria_id for a in datos.articulos}
    categorias = {c.id: c for c in db.scalars(select(Categoria).where(Categoria.id.in_(ids)))}
    if len(categorias) != len(ids) or not all(c.activo for c in categorias.values()):
        raise HTTPException(400, "Una de las categorías no existe o está inactiva")

    tasacion_total = sum((a.valor_tasacion for a in datos.articulos), Decimal("0"))
    maximo = monto_maximo([(a.valor_tasacion, categorias[a.categoria_id].porcentaje_prestamo) for a in datos.articulos])
    puede_modificar = actual.tiene_permiso("empenos.modificar_tasa")
    minimo = Decimal(_param(db, "empeno_monto_minimo", "0"))
    if datos.monto_prestamo < minimo:
        raise HTTPException(400, f"El monto mínimo de préstamo es S/ {minimo}")
    if datos.monto_prestamo > tasacion_total:
        raise HTTPException(400, "El préstamo no puede superar el valor de tasación")
    if datos.monto_prestamo > maximo and not puede_modificar:
        raise HTTPException(400, f"El monto máximo según la categoría es S/ {maximo}")

    # Las condiciones las define la categoría del artículo de mayor valor
    principal = categorias[max(datos.articulos, key=lambda a: a.valor_tasacion).categoria_id]
    cond = {
        "tasa_interes_mensual": principal.tasa_interes_mensual,
        "tasa_mora_diaria": principal.tasa_mora_diaria,
        "plazo_dias": principal.plazo_dias,
        "dias_gracia": principal.dias_gracia,
        "dias_minimos_cobro": principal.dias_minimos_cobro,
    }
    if datos.condiciones:
        pedidas = datos.condiciones.model_dump()
        if any(Decimal(str(pedidas[k])) != Decimal(str(v)) for k, v in cond.items()):
            if not puede_modificar:
                raise HTTPException(403, "No tiene permiso para modificar las condiciones de la categoría")
            cond = pedidas

    sesion = caja_svc.exigir_caja(db, actual)
    metodo = caja_svc.validar_metodo(db, datos.metodo_desembolso, datos.referencia_desembolso)
    if metodo.es_efectivo:
        disponible = Decimal(caja_svc.resumen(db, sesion)["efectivo_esperado"])
        if datos.monto_prestamo > disponible:
            raise HTTPException(400, f"Efectivo insuficiente en caja (disponible S/ {disponible})")

    hoy = ahora().date()
    e = Empeno(
        codigo=siguiente(db, sede_id, "EMPENO"),
        sucursal_id=sede_id,
        cliente_id=cliente.id,
        usuario_id=actual.id,
        categoria_id=principal.id,
        fecha_inicio=hoy,
        fecha_vencimiento=hoy + timedelta(days=cond["plazo_dias"]),
        valor_tasacion=tasacion_total,
        capital_inicial=datos.monto_prestamo,
        capital_pendiente=datos.monto_prestamo,
        metodo_desembolso=metodo.codigo,
        observaciones=datos.observaciones,
        articulos=[ArticuloEmpeno(**a.model_dump()) for a in datos.articulos],
        **cond,
    )
    db.add(e)
    db.flush()
    caja_svc.registrar(db, sesion=sesion, usuario=actual, tipo="EGRESO", concepto="DESEMBOLSO_EMPENO",
                       descripcion=f"Empeño {e.codigo} - {cliente.nombre_completo}", monto=e.capital_inicial,
                       metodo_pago=metodo.codigo, referencia=datos.referencia_desembolso, empeno_id=e.id)
    registrar(db, request=request, usuario=actual, accion="CREAR", entidad="empenos", entidad_id=e.id,
              descripcion=f"{e.codigo}: S/ {e.capital_inicial} a {cliente.nombre_completo}"
              + (" (monto sobre el máximo de categoría)" if datos.monto_prestamo > maximo else ""))
    db.commit()
    db.refresh(e)
    return _salida(e)


@router.post("/{empeno_id}/pagos", response_model=PagoOut, status_code=201)
def pagar(empeno_id: int, datos: PagoIn, request: Request, db: Session = Depends(get_db),
          actual: Usuario = Depends(requiere("empenos.pagar"))):
    sincronizar_estados(db)
    e = _obtener(db, actual, empeno_id, bloquear=True)
    if e.estado not in ACTIVOS:
        raise HTTPException(409, f"No se puede pagar: el empeño está en estado {e.estado}")
    sesion = caja_svc.exigir_caja(db, actual)
    metodo = caja_svc.validar_metodo(db, datos.metodo_pago, datos.referencia)

    hoy = ahora().date()
    liq = liquidacion(e, hoy)
    if datos.monto_capital > e.capital_pendiente:
        raise HTTPException(400, f"El abono supera el capital pendiente (S/ {e.capital_pendiente})")

    autorizador = None
    if datos.descuento > 0:
        if datos.descuento > liq.minimo_refrendo:
            raise HTTPException(400, "El descuento no puede superar los intereses y la mora")
        autorizador = _autorizador(db, request, actual, datos.autorizacion, e, datos.descuento)

    capital_despues = e.capital_pendiente - datos.monto_capital
    if capital_despues == 0:
        tipo = "DESEMPENO"
    elif datos.monto_capital > 0:
        tipo = "ABONO"
    else:
        tipo = "REFRENDO"
    total = liq.minimo_refrendo - datos.descuento + datos.monto_capital

    vencimiento_anterior = e.fecha_vencimiento
    if tipo == "DESEMPENO":
        e.estado = "DESEMPENADO"
        e.fecha_cierre = ahora()
        vencimiento_nuevo = None
        for a in e.articulos:
            a.estado = "DEVUELTO"
    else:
        e.estado = "VIGENTE"
        e.fecha_inicio = hoy
        e.fecha_vencimiento = hoy + timedelta(days=e.plazo_dias)
        e.total_refrendos += 1
        vencimiento_nuevo = e.fecha_vencimiento
    capital_antes = e.capital_pendiente
    e.capital_pendiente = capital_despues

    pago = PagoEmpeno(
        codigo=siguiente(db, e.sucursal_id, "PAGO_EMPENO"),
        empeno_id=e.id,
        sesion_caja_id=sesion.id,
        usuario_id=actual.id,
        tipo=tipo,
        dias_cobrados=liq.dias_cobrados,
        dias_atraso=liq.dias_atraso,
        interes=liq.interes,
        mora=liq.mora,
        descuento=datos.descuento,
        capital=datos.monto_capital,
        total=total,
        capital_antes=capital_antes,
        capital_despues=capital_despues,
        vencimiento_anterior=vencimiento_anterior,
        vencimiento_nuevo=vencimiento_nuevo,
        metodo_pago=metodo.codigo,
        referencia=datos.referencia,
        motivo_descuento=datos.motivo_descuento,
        autorizado_por_id=autorizador.id if autorizador else None,
    )
    db.add(pago)
    db.flush()
    if total > 0:
        caja_svc.registrar(db, sesion=sesion, usuario=actual, tipo="INGRESO", concepto="PAGO_EMPENO",
                           descripcion=f"{tipo.capitalize()} {e.codigo} - {e.cliente.nombre_completo}",
                           monto=total, metodo_pago=metodo.codigo, referencia=datos.referencia,
                           empeno_id=e.id, pago_empeno_id=pago.id)
    detalle = f"{pago.codigo} {tipo} de {e.codigo}: S/ {total}"
    if datos.descuento > 0:
        detalle += f" (descuento S/ {datos.descuento} autorizado por {autorizador.username}: {datos.motivo_descuento})"
    registrar(db, request=request, usuario=actual, accion=f"PAGO_{tipo}", entidad="empenos", entidad_id=e.id,
              descripcion=detalle)
    db.commit()
    db.refresh(pago)
    return pago


@router.post("/{empeno_id}/anular", response_model=EmpenoOut)
def anular(empeno_id: int, datos: AnularIn, request: Request, db: Session = Depends(get_db),
           actual: Usuario = Depends(requiere("empenos.anular"))):
    e = _obtener(db, actual, empeno_id, bloquear=True)
    if e.estado not in ACTIVOS:
        raise HTTPException(409, f"No se puede anular un empeño en estado {e.estado}")
    if e.pagos:
        raise HTTPException(409, "No se puede anular: el empeño ya tiene pagos registrados")
    sesion = caja_svc.exigir_caja(db, actual)
    e.estado = "ANULADO"
    e.fecha_cierre = ahora()
    e.motivo_anulacion = datos.motivo
    for a in e.articulos:
        a.estado = "DEVUELTO"
    # El cliente devuelve el dinero recibido: vuelve a la caja por el mismo medio
    caja_svc.registrar(db, sesion=sesion, usuario=actual, tipo="INGRESO", concepto="ANULACION_EMPENO",
                       descripcion=f"Anulación {e.codigo}: {datos.motivo}", monto=e.capital_inicial,
                       metodo_pago=e.metodo_desembolso, empeno_id=e.id)
    registrar(db, request=request, usuario=actual, accion="ANULAR", entidad="empenos", entidad_id=e.id,
              descripcion=f"{e.codigo}: {datos.motivo}")
    db.commit()
    return _salida(e)


@router.post("/{empeno_id}/entrega-voluntaria", response_model=EmpenoOut)
def entrega_voluntaria(empeno_id: int, datos: EntregaIn, request: Request, db: Session = Depends(get_db),
                       actual: Usuario = Depends(requiere("empenos.pagar"))):
    """Remate anticipado: el cliente deja los bienes y con ellos se cancela su deuda (capital + interés + mora).

    Los bienes pasan al inventario como en un remate. Si la casa le entrega al cliente una diferencia (como máximo,
    tasación − deuda), sale de la caja y queda registrada como gasto de la categoría "Entrega voluntaria".
    Requiere el permiso `empenos.entrega_voluntaria` o la autorización de un supervisor.
    """
    from app.services.inventario import ingresar_remates

    sincronizar_estados(db)
    e = _obtener(db, actual, empeno_id, bloquear=True)
    if e.estado not in ACTIVOS:
        raise HTTPException(409, f"No se puede recibir la entrega: el empeño está en estado {e.estado}")
    hoy = ahora().date()
    liq = liquidacion(e, hoy)
    maximo = max(Decimal("0"), e.valor_tasacion - liq.total_desempeno)
    if datos.diferencia > maximo:
        raise HTTPException(400, f"La diferencia no puede superar S/ {maximo} (tasación − deuda a la fecha)")

    autorizador = autorizar(db, request, actual, datos.autorizacion, "empenos.entrega_voluntaria",
                            operacion="EMPENO_ENTREGA", referencia_id=e.id, monto=datos.diferencia)

    cliente = e.cliente.nombre_completo
    gasto = None
    metodo = None
    if datos.diferencia > 0:
        sesion = caja_svc.exigir_caja(db, actual)
        metodo = caja_svc.validar_metodo(db, datos.metodo_pago, datos.referencia)
        if metodo.es_efectivo:
            disponible = Decimal(caja_svc.resumen(db, sesion)["efectivo_esperado"])
            if datos.diferencia > disponible:
                raise HTTPException(400, f"Efectivo insuficiente en caja (disponible S/ {disponible})")
        gasto = Gasto(
            codigo=siguiente(db, e.sucursal_id, "GASTO"),
            sucursal_id=e.sucursal_id, usuario_id=actual.id, sesion_caja_id=sesion.id,
            fecha=hoy, categoria="Entrega voluntaria",
            descripcion=f"Diferencia entregada al cliente por el empeño {e.codigo}"[:250],
            monto=datos.diferencia, metodo_pago=metodo.codigo, referencia=datos.referencia,
            proveedor=cliente[:150], desde_caja=True,
        )
        db.add(gasto)
        db.flush()
        caja_svc.registrar(db, sesion=sesion, usuario=actual, tipo="EGRESO", concepto="GASTO",
                           descripcion=f"Entrega voluntaria {e.codigo}: diferencia a {cliente}",
                           monto=datos.diferencia, metodo_pago=metodo.codigo, referencia=datos.referencia,
                           empeno_id=e.id)

    db.add(EntregaEmpeno(
        empeno_id=e.id, usuario_id=actual.id,
        autorizado_por_id=autorizador.id if autorizador.id != actual.id else None,
        motivo=datos.motivo, capital=liq.capital, interes=liq.interes, mora=liq.mora, deuda=liq.total_desempeno,
        valor_tasacion=e.valor_tasacion, diferencia=datos.diferencia,
        metodo_pago=metodo.codigo if metodo else None, referencia=datos.referencia if metodo else None,
        gasto_id=gasto.id if gasto else None,
    ))
    e.estado = "REMATE"
    e.fecha_cierre = ahora()
    for a in e.articulos:
        if a.estado == "EN_CUSTODIA":
            a.estado = "EN_REMATE"
    db.flush()
    ingresados = ingresar_remates(db)

    detalle = f"{e.codigo}: {cliente} entrega los bienes; se cancela la deuda de S/ {liq.total_desempeno}"
    if gasto:
        detalle += f"; se le entregan S/ {datos.diferencia} (gasto {gasto.codigo})"
    if autorizador.id != actual.id:
        detalle += f"; autorizado por {autorizador.username}"
    registrar(db, request=request, usuario=actual, accion="ENTREGA_VOLUNTARIA", entidad="empenos", entidad_id=e.id,
              descripcion=f"{detalle}. Motivo: {datos.motivo}")
    if ingresados:
        eventos.aviso(db, "Artículos en remate",
                      f"Entrega voluntaria {e.codigo}: {ingresados} artículo{'s' if ingresados != 1 else ''} "
                      "pasaron al inventario; fije su precio de venta",
                      enlace="/inventario", permiso="inventario.editar", excluir_usuario=actual.id)
    db.commit()
    db.refresh(e)
    return _salida(e)


# ---------------------------------------------------------------- fotos
@router.post("/articulos/{articulo_id}/fotos", response_model=FotoOut, status_code=201)
async def subir_foto(articulo_id: int, request: Request, archivo: UploadFile = File(...),
                     db: Session = Depends(get_db), actual: Usuario = Depends(requiere("empenos.crear"))):
    articulo = db.get(ArticuloEmpeno, articulo_id)
    if articulo is None:
        raise HTTPException(404, "Artículo no encontrado")
    exigir_misma_sede(db, actual, articulo.empeno.sucursal_id, "Este empeño")
    if len(articulo.fotos) >= MAX_FOTOS:
        raise HTTPException(400, f"Máximo {MAX_FOTOS} fotos por artículo")
    nombre = await archivos.guardar_imagen(archivo, SUBCARPETA)
    foto = ArticuloFoto(articulo_id=articulo.id, archivo=nombre)
    db.add(foto)
    registrar(db, request=request, usuario=actual, accion="SUBIR_ARCHIVO", entidad="empenos",
              entidad_id=articulo.empeno_id, descripcion=f"Foto de {articulo.descripcion}")
    db.commit()
    return foto


@router.delete("/fotos/{foto_id}", response_model=Mensaje)
def eliminar_foto(foto_id: int, request: Request, db: Session = Depends(get_db),
                  actual: Usuario = Depends(requiere("empenos.crear"))):
    foto = db.get(ArticuloFoto, foto_id)
    if foto is None:
        raise HTTPException(404, "Foto no encontrada")
    exigir_misma_sede(db, actual, foto.articulo.empeno.sucursal_id, "Este empeño")
    nombre, empeno_id = foto.archivo, foto.articulo.empeno_id
    db.delete(foto)
    registrar(db, request=request, usuario=actual, accion="ELIMINAR_ARCHIVO", entidad="empenos", entidad_id=empeno_id)
    db.commit()
    archivos.eliminar(SUBCARPETA, nombre)
    return Mensaje(mensaje="Foto eliminada")


@router.get("/archivos/{nombre}")
def ver_foto(nombre: str, actual: Usuario = Depends(requiere("empenos.ver"))):
    return FileResponse(archivos.ruta_segura(SUBCARPETA, nombre), headers={"Cache-Control": "private, max-age=3600"})


# ---------------------------------------------------------------- impresión
def _pdf(contenido: bytes, nombre: str) -> Response:
    return Response(contenido, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{nombre}"'})


@router.get("/{empeno_id}/contrato.pdf")
def contrato(empeno_id: int, db: Session = Depends(get_db), actual: Usuario = Depends(requiere("empenos.ver"))):
    e = _obtener(db, actual, empeno_id)
    return _pdf(pdf.contrato_empeno(db, e), f"contrato-{e.codigo}.pdf")


@router.get("/{empeno_id}/declaracion-jurada.pdf")
def declaracion_jurada(empeno_id: int, db: Session = Depends(get_db), actual: Usuario = Depends(requiere("empenos.ver"))):
    e = _obtener(db, actual, empeno_id)
    return _pdf(pdf.declaracion_jurada_origen(db, e), f"declaracion-jurada-{e.codigo}.pdf")


@router.get("/{empeno_id}/ticket.pdf")
def ticket_empeno(empeno_id: int, db: Session = Depends(get_db), actual: Usuario = Depends(requiere("empenos.ver"))):
    e = _obtener(db, actual, empeno_id)
    return _pdf(pdf.ticket_empeno(db, e), f"ticket-{e.codigo}.pdf")


@router.get("/{empeno_id}/acta-entrega.pdf")
def acta_entrega(empeno_id: int, db: Session = Depends(get_db), actual: Usuario = Depends(requiere("empenos.ver"))):
    e = _obtener(db, actual, empeno_id)
    if e.entrega is None:
        raise HTTPException(404, "Este empeño no tiene entrega voluntaria")
    return _pdf(pdf.acta_entrega_voluntaria(db, e), f"acta-entrega-{e.codigo}.pdf")


@router.get("/pagos/{pago_id}/ticket.pdf")
def ticket_pago(pago_id: int, db: Session = Depends(get_db), actual: Usuario = Depends(requiere("empenos.ver"))):
    p = db.get(PagoEmpeno, pago_id)
    if p is None:
        raise HTTPException(404, "Pago no encontrado")
    exigir_misma_sede(db, actual, p.empeno.sucursal_id, "Este pago")
    return _pdf(pdf.ticket_pago(db, p), f"ticket-{p.codigo}.pdf")
