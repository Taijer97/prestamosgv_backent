"""Importe en letras para la leyenda 1000 del comprobante: «DOSCIENTOS TREINTA Y SEIS CON 00/100 SOLES»."""

from decimal import ROUND_HALF_UP, Decimal

UNIDADES = ["", "UNO", "DOS", "TRES", "CUATRO", "CINCO", "SEIS", "SIETE", "OCHO", "NUEVE", "DIEZ", "ONCE", "DOCE",
            "TRECE", "CATORCE", "QUINCE", "DIECISEIS", "DIECISIETE", "DIECIOCHO", "DIECINUEVE", "VEINTE",
            "VEINTIUNO", "VEINTIDOS", "VEINTITRES", "VEINTICUATRO", "VEINTICINCO", "VEINTISEIS", "VEINTISIETE",
            "VEINTIOCHO", "VEINTINUEVE"]
DECENAS = ["", "", "", "TREINTA", "CUARENTA", "CINCUENTA", "SESENTA", "SETENTA", "OCHENTA", "NOVENTA"]
CENTENAS = ["", "CIENTO", "DOSCIENTOS", "TRESCIENTOS", "CUATROCIENTOS", "QUINIENTOS", "SEISCIENTOS", "SETECIENTOS",
            "OCHOCIENTOS", "NOVECIENTOS"]


def _menor_mil(n: int) -> str:
    if n == 0:
        return ""
    if n == 100:
        return "CIEN"
    c, resto = divmod(n, 100)
    partes = [CENTENAS[c]] if c else []
    if resto < 30:
        partes.append(UNIDADES[resto])
    else:
        d, u = divmod(resto, 10)
        partes.append(DECENAS[d] + (f" Y {UNIDADES[u]}" if u else ""))
    return " ".join(p for p in partes if p)


def entero_en_letras(n: int) -> str:
    if n == 0:
        return "CERO"
    millones, resto = divmod(n, 1_000_000)
    miles, unidades = divmod(resto, 1000)
    partes = []
    if millones:
        partes.append("UN MILLON" if millones == 1 else f"{entero_en_letras(millones)} MILLONES")
    if miles:
        partes.append("MIL" if miles == 1 else f"{_menor_mil(miles)} MIL")
    if unidades:
        partes.append(_menor_mil(unidades))
    # «UNO» delante de un sustantivo se apocopa: VEINTIUN MIL, UN MILLON
    return " ".join(partes).replace("VEINTIUNO MIL", "VEINTIUN MIL").replace("UNO MIL", "UN MIL")


def importe_en_letras(monto: Decimal, moneda: str = "SOLES") -> str:
    monto = Decimal(monto).quantize(Decimal("0.01"), ROUND_HALF_UP)
    entero = int(monto)
    centimos = int((monto - entero) * 100)
    return f"{entero_en_letras(entero)} CON {centimos:02d}/100 {moneda}"
