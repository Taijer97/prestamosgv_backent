"""Reglas del ingreso con DNI y PIN.

- DNI: 8 dígitos.
- PIN: exactamente 6 dígitos, sin patrones obvios (todos iguales, consecutivos, parte del DNI).
- Tras MAX_INTENTOS_LOGIN fallos, la cuenta se bloquea MINUTOS_BLOQUEO_LOGIN (un administrador puede desbloquearla).
"""

import re

PATRON_DNI = r"^\d{8}$"
PATRON_PIN = r"^\d{6}$"


def validar_dni(v: str) -> str:
    v = (v or "").strip()
    if not re.fullmatch(PATRON_DNI, v):
        raise ValueError("El DNI debe tener 8 dígitos")
    return v


def pin_debil(pin: str, dni: str | None = None) -> str | None:
    """Motivo por el que un PIN no es aceptable, o None si es válido."""
    if not re.fullmatch(PATRON_PIN, pin or ""):
        return "El PIN debe tener exactamente 6 dígitos"
    if len(set(pin)) == 1:
        return "El PIN no puede tener todos los dígitos iguales"
    digitos = [int(c) for c in pin]
    pasos = {b - a for a, b in zip(digitos, digitos[1:])}
    if pasos in ({1}, {-1}):
        return "El PIN no puede ser una secuencia (como 123456 o 654321)"
    if len(set(pin)) <= 2:
        return "El PIN es muy fácil de adivinar: use más dígitos distintos"
    if dni and pin in dni:
        return "El PIN no puede ser parte de su DNI"
    return None


def validar_pin(v: str) -> str:
    motivo = pin_debil(v)
    if motivo:
        raise ValueError(motivo)
    return v
