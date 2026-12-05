"""Cronograma de cuotas fijas.

- FRANCES: cuota constante; cada cuota paga el interés del saldo y el resto amortiza capital.
- FLAT: interés simple sobre el monto inicial repartido en partes iguales (cuota constante).
La tasa del periodo se obtiene proporcionalmente de la mensual (semanal = 7/30, quincenal = 1/2).
"""

import calendar
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from app.services.calculo import redondear

DIAS_PERIODO = {"SEMANAL": 7, "QUINCENAL": 15, "MENSUAL": 30}
CERO = Decimal("0")


@dataclass
class FilaCronograma:
    numero: int
    fecha_vencimiento: date
    capital: Decimal
    interes: Decimal
    monto: Decimal
    saldo_despues: Decimal


def sumar_meses(f: date, meses: int) -> date:
    mes = f.month - 1 + meses
    anio = f.year + mes // 12
    mes = mes % 12 + 1
    return date(anio, mes, min(f.day, calendar.monthrange(anio, mes)[1]))


def fecha_cuota(primera: date, frecuencia: str, indice: int) -> date:
    """Fecha de la cuota `indice` (0 = primera)."""
    if frecuencia == "MENSUAL":
        return sumar_meses(primera, indice)
    return primera + timedelta(days=DIAS_PERIODO[frecuencia] * indice)


def primera_fecha_sugerida(desembolso: date, frecuencia: str) -> date:
    return fecha_cuota(desembolso, frecuencia, 1)


def tasa_periodo(tasa_mensual: Decimal, frecuencia: str) -> Decimal:
    return tasa_mensual / Decimal(100) * Decimal(DIAS_PERIODO[frecuencia]) / Decimal(30)


def cronograma(monto: Decimal, tasa_mensual: Decimal, n: int, frecuencia: str, metodo: str,
               primera: date) -> list[FilaCronograma]:
    i = tasa_periodo(tasa_mensual, frecuencia)
    filas: list[FilaCronograma] = []
    saldo = monto

    if metodo == "FLAT":
        interes_total = redondear(monto * i * n)
        interes_cuota = redondear(interes_total / n)
        capital_cuota = redondear(monto / n)
        for k in range(n):
            ultima = k == n - 1
            capital = saldo if ultima else capital_cuota
            interes = interes_total - interes_cuota * (n - 1) if ultima else interes_cuota
            saldo = saldo - capital
            filas.append(FilaCronograma(k + 1, fecha_cuota(primera, frecuencia, k), capital, interes,
                                        capital + interes, saldo))
        return filas

    # Francés
    if i == 0:
        cuota = redondear(monto / n)
    else:
        cuota = redondear(monto * i / (1 - (1 + i) ** -n))
    for k in range(n):
        interes = redondear(saldo * i)
        ultima = k == n - 1
        capital = saldo if ultima else min(cuota - interes, saldo)
        saldo = saldo - capital
        filas.append(FilaCronograma(k + 1, fecha_cuota(primera, frecuencia, k), capital, interes,
                                    capital + interes, saldo))
    return filas


def tcea_aproximada(tasa_mensual: Decimal) -> Decimal:
    """Tasa efectiva anual equivalente (sin comisiones ni seguros)."""
    m = float(tasa_mensual) / 100
    return Decimal(str(round(((1 + m) ** 12 - 1) * 100, 2)))
