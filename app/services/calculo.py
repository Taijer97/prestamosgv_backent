"""Cálculo de intereses, mora y estado de un empeño.

Reglas (configurables por categoría y copiadas al contrato):
- Interés simple: capital × tasa mensual × días / 30, cobrando como mínimo `dias_minimos_cobro` días.
- Los días se cuentan desde el inicio del periodo actual (fecha del contrato o del último pago).
- Mora: capital × tasa de mora diaria × días transcurridos después del vencimiento.
- Vencido el plazo hay `dias_gracia` días para pagar; después el empeño pasa a remate.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

CENTIMO = Decimal("0.01")
CIEN = Decimal("100")


def redondear(valor: Decimal) -> Decimal:
    return Decimal(valor).quantize(CENTIMO, rounding=ROUND_HALF_UP)


@dataclass
class Condiciones:
    capital: Decimal
    tasa_interes_mensual: Decimal
    tasa_mora_diaria: Decimal
    dias_minimos_cobro: int
    dias_gracia: int
    fecha_inicio: date
    fecha_vencimiento: date


@dataclass
class Liquidacion:
    fecha: date
    capital: Decimal
    dias_transcurridos: int
    dias_cobrados: int
    interes: Decimal
    dias_atraso: int
    mora: Decimal
    minimo_refrendo: Decimal  # interés + mora: lo mínimo para renovar
    total_desempeno: Decimal  # capital + interés + mora
    fecha_limite_gracia: date
    estado: str


def fecha_limite_gracia(vencimiento: date, dias_gracia: int) -> date:
    return vencimiento + timedelta(days=dias_gracia)


def estado_por_fecha(vencimiento: date, dias_gracia: int, hoy: date) -> str:
    if hoy <= vencimiento:
        return "VIGENTE"
    if hoy <= fecha_limite_gracia(vencimiento, dias_gracia):
        return "VENCIDO"
    return "REMATE"


def interes(capital: Decimal, tasa_mensual: Decimal, dias: int) -> Decimal:
    return redondear(capital * tasa_mensual / CIEN * Decimal(dias) / Decimal(30))


def liquidar(c: Condiciones, fecha: date) -> Liquidacion:
    dias = max(0, (fecha - c.fecha_inicio).days)
    dias_cobrados = max(dias, c.dias_minimos_cobro)
    monto_interes = interes(c.capital, c.tasa_interes_mensual, dias_cobrados)
    atraso = max(0, (fecha - c.fecha_vencimiento).days)
    mora = redondear(c.capital * c.tasa_mora_diaria / CIEN * Decimal(atraso))
    minimo = monto_interes + mora
    return Liquidacion(
        fecha=fecha,
        capital=redondear(c.capital),
        dias_transcurridos=dias,
        dias_cobrados=dias_cobrados,
        interes=monto_interes,
        dias_atraso=atraso,
        mora=mora,
        minimo_refrendo=minimo,
        total_desempeno=redondear(c.capital) + minimo,
        fecha_limite_gracia=fecha_limite_gracia(c.fecha_vencimiento, c.dias_gracia),
        estado=estado_por_fecha(c.fecha_vencimiento, c.dias_gracia, fecha),
    )


def monto_maximo(tasaciones: list[tuple[Decimal, Decimal]]) -> Decimal:
    """Suma de (valor de tasación × % de préstamo de su categoría)."""
    return redondear(sum((valor * pct / CIEN for valor, pct in tasaciones), Decimal("0")))
