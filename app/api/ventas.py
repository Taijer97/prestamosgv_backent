"""Punto de venta y apartados."""

from datetime import date, datetime, time, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.sedes import en_sede, exigir_misma_sede, sede_para_operar
from app.core.deps import requiere
from app.core.tiempo import ahora
from app.models.notificacion import ESTADOS_VIGENTES
from app.models import (
    Apartado,
    ApartadoDetalle,
    ApartadoPago,
    Cliente,
    Parametro,
    ProductoInventario,
    Usuario,
    Venta,
    VentaDetalle,
)
from app.schemas.comercial import (
    AbonoIn,
    AnularIn,
    ApartadoIn,
    ApartadoOut,
    CancelarApartadoIn,
    LineaIn,
    PagoApartadoOut,
    VentaIn,
    VentaOut,
)
from app.schemas.comun import Pagina, paginar
from app.schemas.empeno import Autorizacion
from app.services import igv as igv_svc
from app.services import parametros
from app.services import caja as caja_svc
from app.services import pdf
from app.services.auditoria import registrar
from app.services.autorizacion import autorizar
from app.services.calculo import redondear
from app.services.correlativos import siguiente
from app.services.inventario import exigir_vendible

router = APIRouter(tags=["Ventas y apartados"])
CERO = Decimal("0")


def _param(db: Session, clave: str, defecto: str) -> Decimal:
    return Decimal(parametros.valor(db, clave, defecto))


def _cliente(db: Session, cliente_id: int | None, obligatorio: bool) -> Cliente | None:
    if cliente_id is None:
        if obligatorio:
            raise HTTPException(400, "Seleccione un cliente")
        return None
    c = db.get(Cliente, cliente_id)
    if c is None or not c.activo:
        raise HTTPException(400, "Cliente no encontrado o inactivo")
    return c


def _productos(db: Session, request: Request, actual: Usuario, lineas: list[LineaIn],
               aut: Autorizacion | None) -> tuple[list[tuple[ProductoInventario, Decimal]], Usuario | None]:
    """Bloquea los artículos, valida que se puedan vender y si algún precio requiere autorización."""
    ids = [linea.producto_id for linea in lineas]
    if len(set(ids)) != len(ids):
        raise HTTPException(400, "Un artículo está repetido")
    productos = {p.id: p for p in db.scalars(
        select(ProductoInventario).where(ProductoInventario.id.in_(ids)).with_for_update())}
    if len(productos) != len(ids):
        raise HTTPException(404, "Uno de los artículos no existe")
    resultado = []
    bajo_minimo = []
    for linea in lineas:
        p = productos[linea.producto_id]
        exigir_vendible(p, actual.sede_activa_id)
        if linea.precio > p.precio_venta:
            raise HTTPException(400, f"{p.codigo}: el precio no puede superar el de lista (S/ {p.precio_venta})")
        if linea.precio < (p.precio_minimo or p.precio_venta):
            bajo_minimo.append(p.codigo)
        resultado.append((p, linea.precio))
    autorizador = None
    if bajo_minimo:
        # Monto ligado a la autorización: descuento total sobre el precio de lista
        descuento = sum((p.precio_venta - precio for p, precio in resultado), Decimal("0"))
        autorizador = autorizar(db, request, actual, aut, "inventario.descuento", operacion="VENTA", monto=descuento)
    return resultado, autorizador


def _igv(db: Session, sucursal_id: int, total: Decimal, elegida: str | None = None) -> tuple[str, Decimal]:
    """(afectación, IGV incluido): la elegida en la venta o, si no se eligió, la de la sucursal donde se vende."""
    af = elegida or igv_svc.afectacion(db, sucursal_id)
    return af, igv_svc.igv_incluido(db, total, af)


# ======================================================================= ventas
@router.get("/ventas", response_model=Pagina[VentaOut])
def listar_ventas(
    q: str | None = Query(None, max_length=100), estado: str | None = None,
    desde: date | None = None, hasta: date | None = None,
    pagina: int = Query(1, ge=1), tamano: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db), actual: Usuario = Depends(requiere("ventas.ver")),
):
    consulta = (select(Venta).outerjoin(Cliente).where(*en_sede(actual, Venta.sucursal_id))
                .order_by(Venta.fecha.desc(), Venta.id.desc()))
    if q:
        patron = f"%{q.strip()}%"
        consulta = consulta.where(or_(Venta.codigo.ilike(patron), Cliente.numero_documento.ilike(patron),
                                      Cliente.nombres.ilike(patron), Cliente.apellido_paterno.ilike(patron),
                                      Venta.id.in_(select(VentaDetalle.venta_id).where(
                                          VentaDetalle.descripcion.ilike(patron)))))
    if estado:
        consulta = consulta.where(Venta.estado == estado)
    if desde:
        consulta = consulta.where(Venta.fecha >= datetime.combine(desde, time.min))
    if hasta:
        consulta = consulta.where(Venta.fecha <= datetime.combine(hasta, time.max))
    items, total = paginar(db, consulta, pagina, tamano)
    return Pagina(items=items, total=total, pagina=pagina, tamano=tamano)


@router.get("/ventas/{venta_id}", response_model=VentaOut)
def obtener_venta(venta_id: int, db: Session = Depends(get_db), actual: Usuario = Depends(requiere("ventas.ver"))):
    v = db.get(Venta, venta_id)
    if v is None:
        raise HTTPException(404, "Venta no encontrada")
    exigir_misma_sede(db, actual, v.sucursal_id, "Esta venta")
    return v


@router.post("/ventas", response_model=VentaOut, status_code=201)
def vender(datos: VentaIn, request: Request, db: Session = Depends(get_db),
           actual: Usuario = Depends(requiere("ventas.crear"))):
    sede_id = sede_para_operar(actual)
    cliente = _cliente(db, datos.cliente_id, obligatorio=False)
    sesion = caja_svc.exigir_caja(db, actual)
    metodo = caja_svc.validar_metodo(db, datos.metodo_pago, datos.referencia)
    items, autorizador = _productos(db, request, actual, datos.lineas, datos.autorizacion)

    subtotal = sum((p.precio_venta for p, _ in items), CERO)
    total = sum((precio for _, precio in items), CERO)
    afectacion, igv = _igv(db, sede_id, total, datos.afectacion_igv)
    v = Venta(
        codigo=siguiente(db, sede_id, "VENTA"), sucursal_id=sede_id,
        cliente_id=cliente.id if cliente else None, usuario_id=actual.id, sesion_caja_id=sesion.id,
        subtotal=subtotal, descuento=subtotal - total, total=total, igv=igv, afectacion_igv=afectacion,
        costo_total=sum((p.costo for p, _ in items), CERO), metodo_pago=metodo.codigo, referencia=datos.referencia,
        autorizado_por_id=autorizador.id if autorizador else None,
        detalles=[VentaDetalle(producto_id=p.id, descripcion=p.descripcion, precio_lista=p.precio_venta,
                               precio=precio, costo=p.costo) for p, precio in items],
    )
    for p, _ in items:
        p.estado = "VENDIDO"
    db.add(v)
    db.flush()
    caja_svc.registrar(db, sesion=sesion, usuario=actual, tipo="INGRESO", concepto="VENTA",
                       descripcion=f"Venta {v.codigo}" + (f" - {cliente.nombre_completo}" if cliente else ""),
                       monto=total, metodo_pago=metodo.codigo, referencia=datos.referencia)
    registrar(db, request=request, usuario=actual, accion="VENDER", entidad="ventas", entidad_id=v.id,
              descripcion=f"{v.codigo}: {len(items)} artículo(s) por S/ {total}"
              + (f", descuento S/ {v.descuento}" if v.descuento else "")
              + (f" autorizado por {autorizador.username}" if v.autorizado_por_id else ""))
    db.commit()
    db.refresh(v)
    return v


@router.post("/ventas/{venta_id}/anular", response_model=VentaOut)
def anular_venta(venta_id: int, datos: AnularIn, request: Request, db: Session = Depends(get_db),
                 actual: Usuario = Depends(requiere("ventas.anular"))):
    v = db.scalar(select(Venta).where(Venta.id == venta_id).with_for_update())
    if v is None:
        raise HTTPException(404, "Venta no encontrada")
    exigir_misma_sede(db, actual, v.sucursal_id, "Esta venta")
    if v.estado != "COMPLETADA":
        raise HTTPException(409, "La venta ya está anulada")
    if v.apartado_id:
        raise HTTPException(409, "Las ventas que provienen de un apartado no se anulan desde aquí")
    if v.comprobante and v.comprobante.estado in ESTADOS_VIGENTES:
        raise HTTPException(409, f"Anule primero el comprobante {v.comprobante.numero_completo}")
    sesion = caja_svc.exigir_caja(db, actual)
    v.estado = "ANULADA"
    v.motivo_anulacion = datos.motivo
    for d in v.detalles:
        d.producto.estado = "DISPONIBLE"
    caja_svc.registrar(db, sesion=sesion, usuario=actual, tipo="EGRESO", concepto="ANULACION_VENTA",
                       descripcion=f"Anulación {v.codigo}: {datos.motivo}", monto=v.total,
                       metodo_pago=v.metodo_pago or "EFECTIVO")
    registrar(db, request=request, usuario=actual, accion="ANULAR", entidad="ventas", entidad_id=v.id,
              descripcion=f"{v.codigo}: {datos.motivo}")
    db.commit()
    return v


@router.get("/ventas/{venta_id}/ticket.pdf")
def ticket_venta(venta_id: int, db: Session = Depends(get_db), actual: Usuario = Depends(requiere("ventas.ver"))):
    v = db.get(Venta, venta_id)
    if v is None:
        raise HTTPException(404, "Venta no encontrada")
    exigir_misma_sede(db, actual, v.sucursal_id, "Esta venta")
    return Response(pdf.ticket_venta(db, v), media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{v.codigo}.pdf"'})


# ======================================================================= apartados
def _salida_apartado(db: Session, a: Apartado) -> ApartadoOut:
    out = ApartadoOut.model_validate(a)
    out.vencido = a.estado == "VIGENTE" and a.fecha_limite < ahora().date()
    if a.estado == "COMPLETADO":
        out.venta_id = db.scalar(select(Venta.id).where(Venta.apartado_id == a.id))
    return out


def _obtener_apartado(db: Session, usuario: Usuario, apartado_id: int, bloquear: bool = False) -> Apartado:
    consulta = select(Apartado).where(Apartado.id == apartado_id)
    if bloquear:
        consulta = consulta.with_for_update()
    a = db.scalar(consulta)
    if a is None:
        raise HTTPException(404, "Apartado no encontrado")
    exigir_misma_sede(db, usuario, a.sucursal_id, "Este apartado")
    return a


@router.get("/apartados", response_model=Pagina[ApartadoOut])
def listar_apartados(
    q: str | None = Query(None, max_length=100), estado: str | None = None, vencidos: bool = False,
    cliente_id: int | None = None, pagina: int = Query(1, ge=1), tamano: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db), actual: Usuario = Depends(requiere("apartados.ver")),
):
    consulta = (select(Apartado).join(Cliente).where(*en_sede(actual, Apartado.sucursal_id))
                .order_by(Apartado.fecha.desc(), Apartado.id.desc()))
    if q:
        patron = f"%{q.strip()}%"
        consulta = consulta.where(or_(Apartado.codigo.ilike(patron), Cliente.numero_documento.ilike(patron),
                                      Cliente.nombres.ilike(patron), Cliente.apellido_paterno.ilike(patron)))
    if estado:
        consulta = consulta.where(Apartado.estado == estado)
    if vencidos:
        consulta = consulta.where(Apartado.estado == "VIGENTE", Apartado.fecha_limite < ahora().date())
    if cliente_id:
        consulta = consulta.where(Apartado.cliente_id == cliente_id)
    items, total = paginar(db, consulta, pagina, tamano)
    return Pagina(items=[_salida_apartado(db, a) for a in items], total=total, pagina=pagina, tamano=tamano)


@router.get("/apartados/{apartado_id}", response_model=ApartadoOut)
def obtener_apartado(apartado_id: int, db: Session = Depends(get_db),
                     actual: Usuario = Depends(requiere("apartados.ver"))):
    return _salida_apartado(db, _obtener_apartado(db, actual, apartado_id))


def _completar(db: Session, a: Apartado, actual: Usuario) -> Venta:
    """Al pagarse todo, los artículos se venden: se genera la venta (sin movimiento de caja, ya se cobró)."""
    a.estado = "COMPLETADO"
    a.fecha_cierre = ahora()
    subtotal = sum((d.precio_lista for d in a.detalles), CERO)
    afectacion, igv = _igv(db, a.sucursal_id, a.total, a.afectacion_igv)
    v = Venta(
        codigo=siguiente(db, a.sucursal_id, "VENTA"), sucursal_id=a.sucursal_id, cliente_id=a.cliente_id,
        usuario_id=actual.id, apartado_id=a.id, subtotal=subtotal, descuento=subtotal - a.total, total=a.total,
        igv=igv, afectacion_igv=afectacion, costo_total=sum((d.producto.costo for d in a.detalles), CERO),
        detalles=[VentaDetalle(producto_id=d.producto_id, descripcion=d.descripcion, precio_lista=d.precio_lista,
                               precio=d.precio, costo=d.producto.costo) for d in a.detalles],
    )
    for d in a.detalles:
        d.producto.estado = "VENDIDO"
    db.add(v)
    return v


@router.post("/apartados", response_model=ApartadoOut, status_code=201)
def apartar(datos: ApartadoIn, request: Request, db: Session = Depends(get_db),
            actual: Usuario = Depends(requiere("apartados.crear"))):
    sede_id = sede_para_operar(actual)
    cliente = _cliente(db, datos.cliente_id, obligatorio=True)
    if cliente.en_lista_negra:
        raise HTTPException(409, f"Cliente en lista negra: {cliente.motivo_lista_negra}")
    sesion = caja_svc.exigir_caja(db, actual)
    metodo = caja_svc.validar_metodo(db, datos.metodo_pago, datos.referencia)
    items, autorizador = _productos(db, request, actual, datos.lineas, datos.autorizacion)
    total = sum((precio for _, precio in items), CERO)
    minimo = redondear(total * _param(db, "apartado_porcentaje_inicial", "20") / 100)
    if datos.pago_inicial < minimo:
        raise HTTPException(400, f"El pago inicial mínimo es S/ {minimo}")
    if datos.pago_inicial > total:
        raise HTTPException(400, "El pago inicial supera el total")

    a = Apartado(
        codigo=siguiente(db, sede_id, "APARTADO"), sucursal_id=sede_id, cliente_id=cliente.id,
        usuario_id=actual.id, total=total, pagado=datos.pago_inicial,
        afectacion_igv=datos.afectacion_igv or igv_svc.afectacion(db, sede_id),
        fecha_limite=ahora().date() + timedelta(days=int(_param(db, "apartado_dias_plazo", "30"))),
        detalles=[ApartadoDetalle(producto_id=p.id, descripcion=p.descripcion, precio_lista=p.precio_venta,
                                  precio=precio) for p, precio in items],
    )
    for p, _ in items:
        p.estado = "APARTADO"
    db.add(a)
    db.flush()
    pago = ApartadoPago(codigo=siguiente(db, sede_id, "PAGO_APARTADO"), apartado_id=a.id,
                        sesion_caja_id=sesion.id, usuario_id=actual.id, monto=datos.pago_inicial,
                        saldo_despues=total - datos.pago_inicial, metodo_pago=metodo.codigo, referencia=datos.referencia)
    db.add(pago)
    caja_svc.registrar(db, sesion=sesion, usuario=actual, tipo="INGRESO", concepto="ABONO_APARTADO",
                       descripcion=f"Apartado {a.codigo} - {cliente.nombre_completo}", monto=datos.pago_inicial,
                       metodo_pago=metodo.codigo, referencia=datos.referencia)
    if a.pagado == a.total:
        db.flush()
        _completar(db, a, actual)
    registrar(db, request=request, usuario=actual, accion="APARTAR", entidad="apartados", entidad_id=a.id,
              descripcion=f"{a.codigo}: S/ {total}, inicial S/ {datos.pago_inicial}"
              + (f" (precio autorizado por {autorizador.username})" if autorizador else ""))
    db.commit()
    db.refresh(a)
    return _salida_apartado(db, a)


@router.post("/apartados/{apartado_id}/abonos", response_model=PagoApartadoOut, status_code=201)
def abonar(apartado_id: int, datos: AbonoIn, request: Request, db: Session = Depends(get_db),
           actual: Usuario = Depends(requiere("apartados.pagar"))):
    a = _obtener_apartado(db, actual, apartado_id, bloquear=True)
    if a.estado != "VIGENTE":
        raise HTTPException(409, f"El apartado está {a.estado.lower()}")
    if datos.monto > a.saldo:
        raise HTTPException(400, f"El abono supera el saldo (S/ {a.saldo})")
    sesion = caja_svc.exigir_caja(db, actual)
    metodo = caja_svc.validar_metodo(db, datos.metodo_pago, datos.referencia)
    a.pagado += datos.monto
    pago = ApartadoPago(codigo=siguiente(db, a.sucursal_id, "PAGO_APARTADO"), apartado_id=a.id,
                        sesion_caja_id=sesion.id, usuario_id=actual.id, monto=datos.monto, saldo_despues=a.saldo,
                        metodo_pago=metodo.codigo, referencia=datos.referencia)
    db.add(pago)
    caja_svc.registrar(db, sesion=sesion, usuario=actual, tipo="INGRESO", concepto="ABONO_APARTADO",
                       descripcion=f"Abono {a.codigo} - {a.cliente.nombre_completo}", monto=datos.monto,
                       metodo_pago=metodo.codigo, referencia=datos.referencia)
    if a.saldo == 0:
        _completar(db, a, actual)
    registrar(db, request=request, usuario=actual, accion="ABONO", entidad="apartados", entidad_id=a.id,
              descripcion=f"{a.codigo}: abono S/ {datos.monto}, saldo S/ {a.saldo}")
    db.commit()
    db.refresh(pago)
    return pago


@router.post("/apartados/{apartado_id}/cancelar", response_model=ApartadoOut)
def cancelar_apartado(apartado_id: int, datos: CancelarApartadoIn, request: Request, db: Session = Depends(get_db),
                      actual: Usuario = Depends(requiere("apartados.cancelar"))):
    a = _obtener_apartado(db, actual, apartado_id, bloquear=True)
    if a.estado != "VIGENTE":
        raise HTTPException(409, f"El apartado está {a.estado.lower()}")
    penalidad = CERO if datos.sin_penalidad else redondear(
        a.pagado * _param(db, "apartado_penalidad_porcentaje", "10") / 100)
    devolver = a.pagado - penalidad
    if devolver > 0:
        sesion = caja_svc.exigir_caja(db, actual)
        caja_svc.validar_metodo(db, datos.metodo_pago, "-")
        caja_svc.registrar(db, sesion=sesion, usuario=actual, tipo="EGRESO", concepto="DEVOLUCION_APARTADO",
                           descripcion=f"Devolución {a.codigo} - {a.cliente.nombre_completo}", monto=devolver,
                           metodo_pago=datos.metodo_pago)
    a.estado = "CANCELADO"
    a.penalidad = penalidad
    a.devuelto = devolver
    a.motivo_cancelacion = datos.motivo
    a.fecha_cierre = ahora()
    for d in a.detalles:
        d.producto.estado = "DISPONIBLE"
    registrar(db, request=request, usuario=actual, accion="CANCELAR", entidad="apartados", entidad_id=a.id,
              descripcion=f"{a.codigo}: {datos.motivo}. Devuelto S/ {devolver}, penalidad S/ {penalidad}")
    db.commit()
    return _salida_apartado(db, a)


@router.get("/apartados/pagos/{pago_id}/ticket.pdf")
def ticket_abono(pago_id: int, db: Session = Depends(get_db), actual: Usuario = Depends(requiere("apartados.ver"))):
    pago = db.get(ApartadoPago, pago_id)
    if pago is None:
        raise HTTPException(404, "Pago no encontrado")
    exigir_misma_sede(db, actual, pago.apartado.sucursal_id, "Este pago")
    return Response(pdf.ticket_apartado(db, pago), media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{pago.codigo}.pdf"'})
