"""Identificador único de un artículo: número de serie, IMEI (celulares) o placa (vehículos)."""

import re
from typing import Literal

TipoIdentificador = Literal["SERIE", "IMEI", "PLACA"]

ETIQUETAS = {"SERIE": "N.° de serie", "IMEI": "IMEI", "PLACA": "Placa"}

# Placas peruanas: autos ABC-123 / A1B-234, motos 1234-AB / AB-1234 (se aceptan con o sin guion)
_PLACA = re.compile(r"^(?:[A-Z0-9]{3}-?\d{3}|\d{4}-?[A-Z]{2}|[A-Z]{2}-?\d{4})$")


def _luhn_valido(digitos: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digitos)):
        n = int(ch)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def normalizar(tipo: str | None, valor: str | None) -> tuple[str | None, str | None]:
    """Valida y normaliza. Devuelve (tipo, valor). Sin valor no hay tipo; con valor y sin tipo, se asume serie."""
    if valor is None or not valor.strip():
        return None, None
    valor = valor.strip()
    tipo = tipo or "SERIE"
    if tipo == "IMEI":
        digitos = re.sub(r"[\s-]", "", valor)
        if not re.fullmatch(r"\d{15}", digitos):
            raise ValueError("El IMEI debe tener 15 dígitos (márquelo *#06# en el celular)")
        if not _luhn_valido(digitos):
            raise ValueError("El IMEI no es válido: revise los dígitos")
        return tipo, digitos
    if tipo == "PLACA":
        placa = re.sub(r"\s", "", valor).upper()
        if not _PLACA.fullmatch(placa):
            raise ValueError("Placa no válida. Ejemplos: ABC-123 (auto), 1234-AB (moto)")
        # Se guarda siempre con guion para que la búsqueda sea uniforme
        if "-" not in placa:
            if re.fullmatch(r"\d{4}[A-Z]{2}", placa):  # moto 1234AB
                placa = f"{placa[:4]}-{placa[4:]}"
            elif re.fullmatch(r"[A-Z]{2}\d{4}", placa):  # moto AB1234
                placa = f"{placa[:2]}-{placa[2:]}"
            else:  # auto ABC123
                placa = f"{placa[:3]}-{placa[3:]}"
        return tipo, placa
    return tipo, valor[:80]


def texto(tipo: str | None, valor: str | None) -> str:
    """'IMEI 356938035643809', 'Placa ABC-123', 'N.° de serie 5CD12' o '' si no hay."""
    if not valor:
        return ""
    return f"{ETIQUETAS.get(tipo or 'SERIE', 'N.° de serie')} {valor}"
