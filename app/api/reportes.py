"""Reportes de gestión. Cada uno acepta `formato=xlsx` para descargar en Excel."""

from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from io import BytesIO

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import extract, func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import requiere
from app.core.sedes import en_sede, en_sede_de
from app.core.tiempo import ahora
from app.models import (
    CajaMovimiento,
    CajaSesion,
    Categoria,
    Cliente,
    Empeno,
    Gasto,
    PagoEmpeno,
    PagoPrestamo,
    Prestamo,
    Usuario,
    Venta,
)
from app.services import prestamos as svc_prestamos
from app.services.calculo import fecha_limite_gracia
from app.services.empenos import sincronizar_estados

router = APIRouter(prefix="/reportes", tags=["Reportes"])
CERO = Decimal("0")
MESES = ["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto", "Septiembre", "Octubre",
         "Noviembre", "Diciembre"]


def _excel(nombre: str, hojas: list[tuple[str, list[str], list[list]]]) -> Response:
    wb = Workbook()
    wb.remove(wb.active)
    verde = PatternFill("solid", fgColor="0B7A0B")
    for titulo, columnas, filas in hojas:
        ws = wb.create_sheet(titulo[:31])
        ws.append(columnas)
        for celda in ws[1]:
            celda.font = Font(bold=True, color="FFFFFF")
            celda.fill = verde
        for fila in filas:
            ws.append([float(v) if isinstance(v, Decimal) else v for v in fila])
        for i, col in enumerate(columnas, 1):
            largo = max([len(str(col))] + [len(str(f[i - 1])) for f in filas if i - 1 < len(f)])
            ws.column_dimensions[get_column_letter(i)].width = min(45, largo + 2)
        ws.freeze_panes = "A2"
    buffer = BytesIO()
    wb.save(buffer)
    return Response(buffer.getvalue(),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{nombre}.xlsx"'})


def _rango(desde: date, hasta: date) -> tuple[datetime, datetime]:
    if hasta < desde:
        raise HTTPException(400, "Rango de fechas inválido")
    if (hasta - desde).days > 400:
        raise HTTPException(400, "El rango máximo es de 400 días")
    return datetime.combine(desde, time.min), datetime.combine(hasta, time.max)


# ---------------------------------------------------------------- cartera de empeños
@router.get("/cartera-empenos")
def cartera_empenos(formato: str | None = None, dias_remate: int = Query(7, ge=1, le=60),
                    db: Session = Depends(get_db), u: Usuario = Depends(requiere("reportes.ver"))):
    sincronizar_estados(db)
    hoy = ahora().date()
    por_categoria = db.execute(
        select(Categoria.nombre, Empeno.estado, func.count(), func.coalesce(func.sum(Empeno.capital_pendiente), 0))
        .join(Categoria, Empeno.categoria_id == Categoria.id)
        .where(Empeno.estado.in_(("VIGENTE", "VENCIDO", "REMATE")), *en_sede(u, Empeno.sucursal_id))
        .group_by(Categoria.nombre, Empeno.estado)
    ).all()
    categorias: dict[str, dict] = defaultdict(lambda: {"VIGENTE": [0, CERO], "VENCIDO": [0, CERO], "REMATE": [0, CERO]})
    for nombre, estado, n, capital in por_categoria:
        categorias[nombre][estado] = [n, Decimal(str(capital))]
    filas_cat = [{"categoria": c, **{e: {"cantidad": v[0], "capital": str(v[1])} for e, v in d.items()}}
                 for c, d in sorted(categorias.items())]

    por_rematar = []
    for e in db.scalars(select(Empeno).where(Empeno.estado == "VENCIDO", *en_sede(u, Empeno.sucursal_id)).order_by(Empeno.fecha_vencimiento)):
        limite = fecha_limite_gracia(e.fecha_vencimiento, e.dias_gracia)
        if limite <= hoy + timedelta(days=dias_remate):
            por_rematar.append({"id": e.id, "codigo": e.codigo, "cliente": e.cliente.nombre_completo,
                                "telefono": e.cliente.telefono, "articulos": e.articulos_texto,
                                "capital": str(e.capital_pendiente), "vencio": e.fecha_vencimiento.isoformat(),
                                "limite": limite.isoformat(), "dias_restantes": (limite - hoy).days})
    totales = {e: {"cantidad": sum(c[e][0] for c in categorias.values()),
                   "capital": str(sum((c[e][1] for c in categorias.values()), CERO))} for e in ("VIGENTE", "VENCIDO", "REMATE")}
    if formato == "xlsx":
        return _excel("cartera-empenos", [
            ("Por categoría", ["Categoría", "Vigentes", "Capital vigente", "En gracia", "Capital en gracia", "En remate",
                               "Capital en remate"],
             [[c, d["VIGENTE"][0], d["VIGENTE"][1], d["VENCIDO"][0], d["VENCIDO"][1], d["REMATE"][0], d["REMATE"][1]]
              for c, d in sorted(categorias.items())]),
            ("Por rematar", ["Código", "Cliente", "Teléfono", "Artículos", "Capital", "Venció", "Límite", "Días"],
             [[r["codigo"], r["cliente"], r["telefono"], r["articulos"], Decimal(r["capital"]), r["vencio"], r["limite"],
               r["dias_restantes"]] for r in por_rematar]),
        ])
    return {"totales": totales, "por_categoria": filas_cat, "por_rematar": por_rematar}


# ---------------------------------------------------------------- cartera de préstamos y morosidad
TRAMOS = [("Al día", 0, 0), ("1 a 8 días", 1, 8), ("9 a 30 días", 9, 30), ("31 a 60 días", 31, 60),
          ("Más de 60 días", 61, 10**6)]


@router.get("/cartera-prestamos")
def cartera_prestamos(formato: str | None = None, db: Session = Depends(get_db), u: Usuario = Depends(requiere("reportes.ver"))):
    hoy = ahora().date()
    tramos = {t[0]: {"cantidad": 0, "saldo": CERO} for t in TRAMOS}
    atrasados = []
    total = CERO
    for p in db.scalars(select(Prestamo).where(Prestamo.estado == "VIGENTE", *en_sede(u, Prestamo.sucursal_id))):
        d = svc_prestamos.deuda(p, hoy)
        total += d.saldo_capital
        tramo = next(t[0] for t in TRAMOS if t[1] <= d.dias_atraso <= t[2])
        tramos[tramo]["cantidad"] += 1
        tramos[tramo]["saldo"] += d.saldo_capital
        if d.dias_atraso:
            atrasados.append({"id": p.id, "codigo": p.codigo, "cliente": p.cliente.nombre_completo,
                              "telefono": p.cliente.telefono, "dias_atraso": d.dias_atraso,
                              "cuotas_vencidas": d.cuotas_vencidas, "vencido": str(d.total_vencido),
                              "saldo_capital": str(d.saldo_capital)})
    atrasados.sort(key=lambda x: -x["dias_atraso"])
    en_mora = sum((v["saldo"] for k, v in tramos.items() if k != "Al día"), CERO)
    morosidad = (en_mora / total * 100).quantize(Decimal("0.01")) if total else CERO
    if formato == "xlsx":
        return _excel("cartera-prestamos", [
            ("Tramos de atraso", ["Tramo", "Préstamos", "Saldo de capital"],
             [[k, v["cantidad"], v["saldo"]] for k, v in tramos.items()]),
            ("Atrasados", ["Código", "Cliente", "Teléfono", "Días de atraso", "Cuotas vencidas", "Vencido", "Saldo"],
             [[a["codigo"], a["cliente"], a["telefono"], a["dias_atraso"], a["cuotas_vencidas"], Decimal(a["vencido"]),
               Decimal(a["saldo_capital"])] for a in atrasados]),
        ])
    return {"saldo_total": str(total), "saldo_en_mora": str(en_mora), "morosidad": str(morosidad),
            "tramos": [{"tramo": k, "cantidad": v["cantidad"], "saldo": str(v["saldo"])} for k, v in tramos.items()],
            "atrasados": atrasados}


# ---------------------------------------------------------------- flujo de caja
@router.get("/flujo-caja")
def flujo_caja(desde: date, hasta: date, formato: str | None = None, db: Session = Depends(get_db),
               u: Usuario = Depends(requiere("reportes.ver"))):
    ini, fin = _rango(desde, hasta)
    dia = func.date(CajaMovimiento.fecha)
    filas = db.execute(
        select(dia, CajaMovimiento.tipo, func.sum(CajaMovimiento.monto))
        .where(CajaMovimiento.fecha.between(ini, fin), *en_sede_de(u, CajaMovimiento.sesion_id, CajaSesion))
        .group_by(dia, CajaMovimiento.tipo).order_by(dia)
    ).all()
    por_dia: dict[str, dict] = defaultdict(lambda: {"ingresos": CERO, "egresos": CERO})
    for d, tipo, monto in filas:
        por_dia[str(d)]["ingresos" if tipo == "INGRESO" else "egresos"] += Decimal(str(monto))
    conceptos = db.execute(
        select(CajaMovimiento.concepto, CajaMovimiento.tipo, func.count(), func.sum(CajaMovimiento.monto))
        .where(CajaMovimiento.fecha.between(ini, fin), *en_sede_de(u, CajaMovimiento.sesion_id, CajaSesion))
        .group_by(CajaMovimiento.concepto, CajaMovimiento.tipo)
    ).all()
    dias = [{"fecha": d, "ingresos": str(v["ingresos"]), "egresos": str(v["egresos"]),
             "neto": str(v["ingresos"] - v["egresos"])} for d, v in sorted(por_dia.items())]
    por_concepto = sorted(({"concepto": c, "tipo": t, "cantidad": n, "monto": str(Decimal(str(m)))}
                           for c, t, n, m in conceptos), key=lambda x: (x["tipo"], -Decimal(x["monto"])))
    ingresos = sum((Decimal(d["ingresos"]) for d in dias), CERO)
    egresos = sum((Decimal(d["egresos"]) for d in dias), CERO)
    if formato == "xlsx":
        return _excel("flujo-caja", [
            ("Por día", ["Fecha", "Ingresos", "Egresos", "Neto"],
             [[d["fecha"], Decimal(d["ingresos"]), Decimal(d["egresos"]), Decimal(d["neto"])] for d in dias]),
            ("Por concepto", ["Concepto", "Tipo", "Movimientos", "Monto"],
             [[c["concepto"], c["tipo"], c["cantidad"], Decimal(c["monto"])] for c in por_concepto]),
        ])
    return {"ingresos": str(ingresos), "egresos": str(egresos), "neto": str(ingresos - egresos), "dias": dias,
            "por_concepto": por_concepto}


# ---------------------------------------------------------------- ingresos y utilidad por mes
@router.get("/mensual")
def mensual(anio: int = Query(..., ge=2000, le=2100), formato: str | None = None, db: Session = Depends(get_db),
            u: Usuario = Depends(requiere("reportes.ver"))):
    def por_mes(columna_fecha, *columnas, filtro=()):
        mes = extract("month", columna_fecha)
        consulta = (select(mes, *[func.coalesce(func.sum(c), 0) for c in columnas])
                    .where(extract("year", columna_fecha) == anio, *filtro).group_by(mes))
        return {int(f[0]): [Decimal(str(x)) for x in f[1:]] for f in db.execute(consulta).all()}

    emp = por_mes(PagoEmpeno.fecha, PagoEmpeno.interes, PagoEmpeno.mora, PagoEmpeno.descuento,
                  filtro=en_sede_de(u, PagoEmpeno.empeno_id, Empeno))
    pre = por_mes(PagoPrestamo.fecha, PagoPrestamo.aplicado_interes, PagoPrestamo.aplicado_mora,
                  filtro=en_sede_de(u, PagoPrestamo.prestamo_id, Prestamo))
    ven = por_mes(Venta.fecha, Venta.total, Venta.costo_total,
                  filtro=(Venta.estado == "COMPLETADA", *en_sede(u, Venta.sucursal_id)))
    gas = por_mes(Gasto.fecha, Gasto.monto, filtro=(Gasto.anulado.is_(False), *en_sede(u, Gasto.sucursal_id)))
    meses = []
    for m in range(1, 13):
        i, mo, de = emp.get(m, [CERO] * 3)
        pi, pm = pre.get(m, [CERO] * 2)
        vt, vc = ven.get(m, [CERO] * 2)
        (g,) = gas.get(m, [CERO])
        ingresos = (i + mo - de) + (pi + pm) + (vt - vc)
        meses.append({"mes": m, "nombre": MESES[m - 1], "empenos": str(i + mo - de), "prestamos": str(pi + pm),
                      "margen_ventas": str(vt - vc), "ingresos": str(ingresos), "gastos": str(g),
                      "utilidad": str(ingresos - g)})
    if formato == "xlsx":
        return _excel(f"resultados-{anio}", [(str(anio), ["Mes", "Empeños", "Préstamos", "Margen ventas", "Ingresos",
                                                          "Gastos", "Utilidad"],
                                              [[x["nombre"]] + [Decimal(x[k]) for k in ("empenos", "prestamos",
                                                                                        "margen_ventas", "ingresos",
                                                                                        "gastos", "utilidad")]
                                               for x in meses])])
    return {"anio": anio, "meses": meses}


# ---------------------------------------------------------------- mejores clientes
@router.get("/clientes")
def clientes(desde: date, hasta: date, formato: str | None = None, limite: int = Query(20, ge=5, le=100),
             db: Session = Depends(get_db), u: Usuario = Depends(requiere("reportes.ver"))):
    ini, fin = _rango(desde, hasta)
    acumulado: dict[int, dict] = defaultdict(lambda: {"empenos": CERO, "prestamos": CERO, "operaciones": 0})
    for cid, monto, n in db.execute(
        select(Empeno.cliente_id, func.sum(PagoEmpeno.interes + PagoEmpeno.mora - PagoEmpeno.descuento), func.count())
        .join(Empeno, PagoEmpeno.empeno_id == Empeno.id)
        .where(PagoEmpeno.fecha.between(ini, fin), *en_sede(u, Empeno.sucursal_id))
        .group_by(Empeno.cliente_id)
    ).all():
        acumulado[cid]["empenos"] += Decimal(str(monto))
        acumulado[cid]["operaciones"] += n
    for cid, monto, n in db.execute(
        select(Prestamo.cliente_id, func.sum(PagoPrestamo.aplicado_interes + PagoPrestamo.aplicado_mora), func.count())
        .join(Prestamo, PagoPrestamo.prestamo_id == Prestamo.id)
        .where(PagoPrestamo.fecha.between(ini, fin), *en_sede(u, Prestamo.sucursal_id))
        .group_by(Prestamo.cliente_id)
    ).all():
        acumulado[cid]["prestamos"] += Decimal(str(monto))
        acumulado[cid]["operaciones"] += n
    ranking = sorted(acumulado.items(), key=lambda x: -(x[1]["empenos"] + x[1]["prestamos"]))[:limite]
    nombres = {c.id: c for c in db.scalars(select(Cliente).where(Cliente.id.in_([cid for cid, _ in ranking])))}
    filas = [{"id": cid, "cliente": nombres[cid].nombre_completo, "documento": nombres[cid].numero_documento,
              "calificacion": nombres[cid].calificacion, "pagos": d["operaciones"], "intereses_empenos": str(d["empenos"]),
              "intereses_prestamos": str(d["prestamos"]), "total": str(d["empenos"] + d["prestamos"])}
             for cid, d in ranking]
    if formato == "xlsx":
        return _excel("mejores-clientes", [("Clientes", ["Cliente", "Documento", "Calificación", "Pagos",
                                                         "Intereses empeños", "Intereses préstamos", "Total"],
                                            [[f["cliente"], f["documento"], f["calificacion"], f["pagos"],
                                              Decimal(f["intereses_empenos"]), Decimal(f["intereses_prestamos"]),
                                              Decimal(f["total"])] for f in filas])])
    return {"clientes": filas}
