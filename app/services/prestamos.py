"""Deuda, mora, aplicación de pagos y evaluación crediticia de préstamos.

Reglas:
- Mora: (capital + interés pendientes de la cuota) × tasa de mora diaria × días de atraso, solo si el
  atraso supera los días de gracia. Se descuenta la mora ya pagada o condonada.
- Orden de aplicación de un pago: cuota más antigua primero; dentro de cada cuota mora → interés → capital.
- Cancelación anticipada: se paga lo vencido, el interés devengado de la cuota en curso (proporcional a los
  días transcurridos) y el capital pendiente; el interés futuro no devengado se condona.
"""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Cliente, CuotaPrestamo, Empeno, Prestamo
from app.services.amortizacion import DIAS_PERIODO
from app.services.calculo import redondear

CERO = Decimal("0")


@dataclass
class EstadoCuota:
    cuota: CuotaPrestamo
    capital: Decimal
    interes: Decimal
    mora: Decimal
    dias_atraso: int
    vencida: bool

    @property
    def total(self) -> Decimal:
        return self.capital + self.interes + self.mora


def estado_cuota(p: Prestamo, c: CuotaPrestamo, hoy: date) -> EstadoCuota:
    capital = c.capital - c.pagado_capital
    interes = c.interes - c.pagado_interes - c.interes_condonado
    if c.estado == "PAGADA":
        return EstadoCuota(c, CERO, CERO, CERO, 0, False)
    atraso = max(0, (hoy - c.fecha_vencimiento).days)
    mora = CERO
    if atraso > p.dias_gracia_mora:
        total_mora = redondear((capital + interes) * p.tasa_mora_diaria / 100 * atraso)
        mora = max(CERO, total_mora - c.pagado_mora - c.mora_condonada)
    return EstadoCuota(c, capital, interes, mora, atraso, c.fecha_vencimiento <= hoy)


@dataclass
class Deuda:
    fecha: date
    saldo_capital: Decimal
    cuotas_vencidas: int
    dias_atraso: int
    vencido_capital: Decimal
    vencido_interes: Decimal
    mora: Decimal
    total_vencido: Decimal
    proxima_cuota: int | None
    proxima_fecha: date | None
    proxima_monto: Decimal
    interes_devengado: Decimal  # de la cuota en curso, para cancelación anticipada
    total_cancelacion: Decimal
    total_pendiente: Decimal  # todas las cuotas + mora (tope para pagos)
    cuotas: list[EstadoCuota] = field(default_factory=list)


def deuda(p: Prestamo, hoy: date) -> Deuda:
    estados = [estado_cuota(p, c, hoy) for c in p.cuotas]
    pendientes = [e for e in estados if e.cuota.estado != "PAGADA"]
    vencidas = [e for e in pendientes if e.vencida]
    futuras = [e for e in pendientes if not e.vencida]

    devengado = CERO
    if futuras:
        actual = futuras[0]
        anterior = [c for c in p.cuotas if c.numero == actual.cuota.numero - 1]
        inicio = anterior[0].fecha_vencimiento if anterior else p.fecha_desembolso
        dias_periodo = max(1, (actual.cuota.fecha_vencimiento - inicio).days) if inicio else DIAS_PERIODO[p.frecuencia]
        transcurridos = max(0, (hoy - inicio).days) if inicio else 0
        devengado = redondear(actual.interes * min(Decimal(1), Decimal(transcurridos) / Decimal(dias_periodo)))

    venc_cap = sum((e.capital for e in vencidas), CERO)
    venc_int = sum((e.interes for e in vencidas), CERO)
    mora = sum((e.mora for e in vencidas), CERO)
    capital_futuro = sum((e.capital for e in futuras), CERO)
    proxima = futuras[0] if futuras else None
    return Deuda(
        fecha=hoy,
        saldo_capital=sum((e.capital for e in pendientes), CERO),
        cuotas_vencidas=len(vencidas),
        dias_atraso=max((e.dias_atraso for e in vencidas), default=0),
        vencido_capital=venc_cap,
        vencido_interes=venc_int,
        mora=mora,
        total_vencido=venc_cap + venc_int + mora,
        proxima_cuota=proxima.cuota.numero if proxima else None,
        proxima_fecha=proxima.cuota.fecha_vencimiento if proxima else None,
        proxima_monto=(proxima.capital + proxima.interes) if proxima else CERO,
        interes_devengado=devengado,
        total_cancelacion=venc_cap + venc_int + mora + devengado + capital_futuro,
        total_pendiente=sum((e.total for e in pendientes), CERO),
        cuotas=estados,
    )


@dataclass
class Aplicacion:
    mora: Decimal = CERO
    interes: Decimal = CERO
    capital: Decimal = CERO
    descuento_mora: Decimal = CERO
    interes_no_devengado: Decimal = CERO
    detalle: list = field(default_factory=list)


def _marcar(c: CuotaPrestamo, hoy: date) -> None:
    pend = (c.capital - c.pagado_capital) + (c.interes - c.pagado_interes - c.interes_condonado)
    if pend <= 0:
        c.estado = "PAGADA"
        c.fecha_pago = hoy
    elif c.pagado_capital > 0 or c.pagado_interes > 0 or c.pagado_mora > 0:
        c.estado = "PARCIAL"


def condonar_mora(d: Deuda, descuento: Decimal) -> Decimal:
    """Condona mora de las cuotas vencidas (más antigua primero). Devuelve lo condonado."""
    restante = descuento
    for e in d.cuotas:
        if restante <= 0:
            break
        if e.mora > 0:
            x = min(e.mora, restante)
            e.cuota.mora_condonada += x
            e.mora -= x
            restante -= x
    return descuento - restante


def aplicar_pago(p: Prestamo, d: Deuda, monto: Decimal, hoy: date) -> Aplicacion:
    """Reparte `monto` entre las cuotas pendientes (ya con la mora condonada aplicada en `d`)."""
    ap = Aplicacion()
    restante = monto
    for e in d.cuotas:
        if restante <= 0:
            break
        c = e.cuota
        if c.estado == "PAGADA":
            continue
        fila = {"cuota": c.numero, "mora": "0", "interes": "0", "capital": "0"}
        for concepto in ("mora", "interes", "capital"):
            pendiente = getattr(e, concepto)
            x = min(pendiente, restante)
            if x <= 0:
                continue
            restante -= x
            setattr(e, concepto, pendiente - x)
            if concepto == "mora":
                c.pagado_mora += x
                ap.mora += x
            elif concepto == "interes":
                c.pagado_interes += x
                ap.interes += x
            else:
                c.pagado_capital += x
                ap.capital += x
            fila[concepto] = str(x)
        _marcar(c, hoy)
        ap.detalle.append(fila)
    return ap


def aplicar_cancelacion(p: Prestamo, d: Deuda, hoy: date) -> Aplicacion:
    """Liquida todo: vencido completo, interés devengado de la cuota en curso y capital del resto."""
    ap = Aplicacion()
    devengado_pendiente = d.interes_devengado
    for e in d.cuotas:
        c = e.cuota
        if c.estado == "PAGADA":
            continue
        if e.vencida:
            interes_cobrado = e.interes
        else:
            interes_cobrado = min(e.interes, devengado_pendiente)
            devengado_pendiente -= interes_cobrado
        condonado = e.interes - interes_cobrado
        c.pagado_mora += e.mora
        c.pagado_interes += interes_cobrado
        c.interes_condonado += condonado
        c.pagado_capital += e.capital
        ap.mora += e.mora
        ap.interes += interes_cobrado
        ap.capital += e.capital
        ap.interes_no_devengado += condonado
        ap.detalle.append({"cuota": c.numero, "mora": str(e.mora), "interes": str(interes_cobrado),
                           "capital": str(e.capital)})
        c.estado = "PAGADA"
        c.fecha_pago = hoy
    return ap


def saldo_capital(p: Prestamo) -> Decimal:
    return sum((c.capital - c.pagado_capital for c in p.cuotas), CERO)


# ---------------------------------------------------------------- evaluación crediticia
def evaluacion(db: Session, cliente: Cliente, hoy: date) -> dict:
    prestamos = list(db.scalars(select(Prestamo).where(Prestamo.cliente_id == cliente.id)))
    activos = [p for p in prestamos if p.estado == "VIGENTE"]
    deuda_prestamos = sum((p.saldo_capital for p in activos), CERO)

    atraso_actual = 0
    atraso_historico = 0
    cuotas_tarde = 0
    for p in prestamos:
        for c in p.cuotas:
            if c.estado == "PAGADA" and c.fecha_pago and c.fecha_pago > c.fecha_vencimiento:
                dias = (c.fecha_pago - c.fecha_vencimiento).days
                atraso_historico = max(atraso_historico, dias)
                if dias > p.dias_gracia_mora:
                    cuotas_tarde += 1
            elif c.estado != "PAGADA" and c.fecha_vencimiento < hoy and p.estado == "VIGENTE":
                atraso_actual = max(atraso_actual, (hoy - c.fecha_vencimiento).days)

    def contar(estado):
        return db.scalar(select(func.count()).select_from(Empeno).where(
            Empeno.cliente_id == cliente.id, Empeno.estado == estado)) or 0

    deuda_empenos = db.scalar(select(func.sum(Empeno.capital_pendiente)).where(
        Empeno.cliente_id == cliente.id, Empeno.estado.in_(("VIGENTE", "VENCIDO")))) or CERO
    rematados = contar("REMATE")
    desempenados = contar("DESEMPENADO")
    cancelados = sum(1 for p in prestamos if p.estado == "CANCELADO")

    peor_atraso = max(atraso_actual, atraso_historico)
    tiene_historial = cancelados or desempenados or rematados or any(p.estado == "VIGENTE" for p in prestamos)
    if cliente.en_lista_negra:
        calificacion = "E"
    elif not tiene_historial:
        calificacion = None
    elif peor_atraso > 30 or rematados >= 3:
        calificacion = "D"
    elif peor_atraso > 8 or rematados >= 1:
        calificacion = "C"
    elif peor_atraso > 0:
        calificacion = "B"
    else:
        calificacion = "A"

    limite = cliente.limite_credito
    return {
        "calificacion": calificacion,
        "en_lista_negra": cliente.en_lista_negra,
        "prestamos_activos": len(activos),
        "prestamos_cancelados": cancelados,
        "deuda_prestamos": str(deuda_prestamos),
        "deuda_empenos": str(deuda_empenos),
        "atraso_actual": atraso_actual,
        "atraso_maximo_historico": atraso_historico,
        "cuotas_pagadas_tarde": cuotas_tarde,
        "empenos_desempenados": desempenados,
        "empenos_rematados": rematados,
        "limite_credito": str(limite) if limite is not None else None,
        "credito_disponible": str(max(CERO, limite - deuda_prestamos)) if limite is not None else None,
    }
