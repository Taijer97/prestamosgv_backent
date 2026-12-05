from datetime import date, datetime, time
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.sedes import en_sede, en_sede_de, exigir_misma_sede, sede_para_operar
from app.core.deps import requiere
from app.core.tiempo import ahora
from app.models import Apartado, Empeno, Gasto, PagoEmpeno, PagoPrestamo, Prestamo, Usuario, Venta
from app.schemas.comercial import CATEGORIAS_GASTO, AnularIn, GastoIn, GastoOut
from app.schemas.comun import Pagina, paginar
from app.services import caja as caja_svc
from app.services.auditoria import registrar
from app.services.correlativos import siguiente

router = APIRouter(tags=["Gastos y resultados"])
CERO = Decimal("0")


@router.get("/gastos/categorias", response_model=list[str])
def categorias(actual: Usuario = Depends(requiere("gastos.ver"))):
    return CATEGORIAS_GASTO


@router.get("/gastos", response_model=Pagina[GastoOut])
def listar(
    categoria: str | None = None, desde: date | None = None, hasta: date | None = None,
    incluir_anulados: bool = False, pagina: int = Query(1, ge=1), tamano: int = Query(30, ge=1, le=100),
    db: Session = Depends(get_db), actual: Usuario = Depends(requiere("gastos.ver")),
):
    consulta = select(Gasto).where(*en_sede(actual, Gasto.sucursal_id)).order_by(Gasto.fecha.desc(), Gasto.id.desc())
    if categoria:
        consulta = consulta.where(Gasto.categoria == categoria)
    if desde:
        consulta = consulta.where(Gasto.fecha >= desde)
    if hasta:
        consulta = consulta.where(Gasto.fecha <= hasta)
    if not incluir_anulados:
        consulta = consulta.where(Gasto.anulado.is_(False))
    items, total = paginar(db, consulta, pagina, tamano)
    return Pagina(items=items, total=total, pagina=pagina, tamano=tamano)


@router.post("/gastos", response_model=GastoOut, status_code=201)
def crear(datos: GastoIn, request: Request, db: Session = Depends(get_db),
          actual: Usuario = Depends(requiere("gastos.crear"))):
    sede_id = sede_para_operar(actual)
    if datos.categoria not in CATEGORIAS_GASTO:
        raise HTTPException(400, "Categoría de gasto no válida")
    hoy = ahora().date()
    fecha = datos.fecha or hoy
    if fecha > hoy:
        raise HTTPException(400, "La fecha del gasto no puede ser futura")
    sesion = None
    metodo = caja_svc.validar_metodo(db, datos.metodo_pago, datos.referencia)
    if datos.desde_caja:
        sesion = caja_svc.exigir_caja(db, actual)
        if metodo.es_efectivo:
            disponible = Decimal(caja_svc.resumen(db, sesion)["efectivo_esperado"])
            if datos.monto > disponible:
                raise HTTPException(400, f"Efectivo insuficiente en caja (disponible S/ {disponible})")
    g = Gasto(codigo=siguiente(db, sede_id, "GASTO"), sucursal_id=sede_id,
              usuario_id=actual.id, sesion_caja_id=sesion.id if sesion else None, fecha=fecha,
              **datos.model_dump(exclude={"fecha"}))
    db.add(g)
    db.flush()
    if sesion:
        caja_svc.registrar(db, sesion=sesion, usuario=actual, tipo="EGRESO", concepto="GASTO",
                           descripcion=f"{g.categoria}: {g.descripcion}", monto=g.monto, metodo_pago=metodo.codigo,
                           referencia=g.referencia)
    registrar(db, request=request, usuario=actual, accion="CREAR", entidad="gastos", entidad_id=g.id,
              descripcion=f"{g.codigo} {g.categoria}: S/ {g.monto} - {g.descripcion}")
    db.commit()
    db.refresh(g)
    return g


@router.post("/gastos/{gasto_id}/anular", response_model=GastoOut)
def anular(gasto_id: int, datos: AnularIn, request: Request, db: Session = Depends(get_db),
           actual: Usuario = Depends(requiere("gastos.anular"))):
    g = db.get(Gasto, gasto_id)
    if g is None:
        raise HTTPException(404, "Gasto no encontrado")
    exigir_misma_sede(db, actual, g.sucursal_id, "Este gasto")
    if g.anulado:
        raise HTTPException(409, "El gasto ya está anulado")
    if g.desde_caja:
        sesion = caja_svc.exigir_caja(db, actual)
        caja_svc.registrar(db, sesion=sesion, usuario=actual, tipo="INGRESO", concepto="ANULACION_GASTO",
                           descripcion=f"Anulación {g.codigo}: {datos.motivo}", monto=g.monto, metodo_pago=g.metodo_pago)
    g.anulado = True
    g.motivo_anulacion = datos.motivo
    registrar(db, request=request, usuario=actual, accion="ANULAR", entidad="gastos", entidad_id=g.id,
              descripcion=f"{g.codigo}: {datos.motivo}")
    db.commit()
    return g


@router.get("/reportes/resultado")
def resultado(desde: date, hasta: date, db: Session = Depends(get_db),
              actual: Usuario = Depends(requiere("reportes.ver"))):
    """Estado de resultados simplificado del periodo (ingresos financieros + margen de ventas − gastos)."""
    if hasta < desde:
        raise HTTPException(400, "Rango de fechas inválido")
    ini, fin = datetime.combine(desde, time.min), datetime.combine(hasta, time.max)

    def suma(*cols, filtro):
        fila = db.execute(select(*[func.coalesce(func.sum(c), 0) for c in cols]).where(*filtro)).one()
        return [Decimal(str(x)) for x in fila]

    int_emp, mora_emp, desc_emp = suma(PagoEmpeno.interes, PagoEmpeno.mora, PagoEmpeno.descuento,
                                       filtro=[PagoEmpeno.fecha.between(ini, fin), *en_sede_de(actual, PagoEmpeno.empeno_id, Empeno)])
    int_pre, mora_pre = suma(PagoPrestamo.aplicado_interes, PagoPrestamo.aplicado_mora,
                             filtro=[PagoPrestamo.fecha.between(ini, fin),
                                     *en_sede_de(actual, PagoPrestamo.prestamo_id, Prestamo)])
    ventas_total, ventas_costo = suma(Venta.total, Venta.costo_total,
                                      filtro=[Venta.fecha.between(ini, fin), Venta.estado == "COMPLETADA",
                                              *en_sede(actual, Venta.sucursal_id)])
    (penalidades,) = suma(Apartado.penalidad, filtro=[Apartado.fecha_cierre.between(ini, fin),
                                                      Apartado.estado == "CANCELADO",
                                                      *en_sede(actual, Apartado.sucursal_id)])
    gastos = {cat: Decimal(str(m)) for cat, m in db.execute(
        select(Gasto.categoria, func.sum(Gasto.monto))
        .where(Gasto.fecha.between(desde, hasta), Gasto.anulado.is_(False), *en_sede(actual, Gasto.sucursal_id))
        .group_by(Gasto.categoria)).all()}
    total_gastos = sum(gastos.values(), CERO)

    ingresos_empenos = int_emp + mora_emp - desc_emp
    ingresos_prestamos = int_pre + mora_pre
    margen_ventas = ventas_total - ventas_costo
    ingresos = ingresos_empenos + ingresos_prestamos + margen_ventas + penalidades
    return {
        "desde": desde, "hasta": hasta,
        "empenos": {"intereses": str(int_emp), "mora": str(mora_emp), "descuentos": str(desc_emp),
                    "total": str(ingresos_empenos)},
        "prestamos": {"intereses": str(int_pre), "mora": str(mora_pre), "total": str(ingresos_prestamos)},
        "ventas": {"ventas": str(ventas_total), "costo": str(ventas_costo), "margen": str(margen_ventas)},
        "penalidades_apartados": str(penalidades),
        "ingresos": str(ingresos),
        "gastos": {k: str(v) for k, v in sorted(gastos.items(), key=lambda x: -x[1])},
        "total_gastos": str(total_gastos),
        "utilidad": str(ingresos - total_gastos),
    }
