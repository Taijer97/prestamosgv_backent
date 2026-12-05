"""Almacén clave-valor con vencimiento: Redis si está configurado, si no la memoria del proceso.

Se usa para la caché de parámetros, el límite de intentos de login por IP y las solicitudes de autorización.
Si Redis deja de responder, la operación cae a memoria y se registra una advertencia (el sistema no se detiene).
"""

import json
import logging
import threading
import time
from typing import Any

import redis

from app.core import redis as conexion

log = logging.getLogger("gyv.almacen")
PREFIJO = "gyv:"

_memoria: dict[str, tuple[str, float | None]] = {}
_candado = threading.Lock()


def _vigente(clave: str) -> str | None:
    dato = _memoria.get(clave)
    if dato is None:
        return None
    valor, vence = dato
    if vence is not None and vence <= time.monotonic():
        _memoria.pop(clave, None)
        return None
    return valor


def _redis():
    return conexion.cliente()


def _fallo(e: Exception) -> None:
    log.warning("Redis no disponible, se usa memoria del proceso: %s", e)


def obtener(clave: str) -> str | None:
    r = _redis()
    if r is not None:
        try:
            return r.get(PREFIJO + clave)
        except redis.RedisError as e:
            _fallo(e)
    with _candado:
        return _vigente(clave)


def guardar(clave: str, valor: str, segundos: int | None = None) -> None:
    r = _redis()
    if r is not None:
        try:
            r.set(PREFIJO + clave, valor, ex=segundos)
            return
        except redis.RedisError as e:
            _fallo(e)
    with _candado:
        _memoria[clave] = (valor, time.monotonic() + segundos if segundos else None)


def guardar_si_no_existe(clave: str, valor: str, segundos: int) -> bool:
    """Operación atómica: True solo para el primero que la ejecuta (sirve como candado de un solo uso)."""
    r = _redis()
    if r is not None:
        try:
            return bool(r.set(PREFIJO + clave, valor, ex=segundos, nx=True))
        except redis.RedisError as e:
            _fallo(e)
    with _candado:
        if _vigente(clave) is not None:
            return False
        _memoria[clave] = (valor, time.monotonic() + segundos)
        return True


def borrar(*claves: str) -> None:
    r = _redis()
    if r is not None:
        try:
            r.delete(*(PREFIJO + c for c in claves))
            return
        except redis.RedisError as e:
            _fallo(e)
    with _candado:
        for c in claves:
            _memoria.pop(c, None)


def incrementar(clave: str, segundos: int) -> int:
    """Suma 1 y devuelve el total; la ventana de tiempo empieza con el primer incremento."""
    r = _redis()
    if r is not None:
        try:
            with r.pipeline() as p:
                p.incr(PREFIJO + clave)
                p.expire(PREFIJO + clave, segundos, nx=True)
                return int(p.execute()[0])
        except redis.RedisError as e:
            _fallo(e)
    with _candado:
        actual = int(_vigente(clave) or 0) + 1
        vence = _memoria.get(clave, (None, time.monotonic() + segundos))[1]
        _memoria[clave] = (str(actual), vence)
        return actual


def claves(prefijo: str) -> list[str]:
    """Claves (sin el prefijo global) que empiezan con `prefijo`."""
    r = _redis()
    if r is not None:
        try:
            return [k[len(PREFIJO):] for k in r.scan_iter(match=f"{PREFIJO}{prefijo}*", count=200)]
        except redis.RedisError as e:
            _fallo(e)
    with _candado:
        return [k for k in list(_memoria) if k.startswith(prefijo) and _vigente(k) is not None]


def obtener_json(clave: str) -> Any:
    texto = obtener(clave)
    return json.loads(texto) if texto else None


def guardar_json(clave: str, valor: Any, segundos: int | None = None) -> None:
    guardar(clave, json.dumps(valor, default=str, ensure_ascii=False), segundos)


def limpiar_memoria() -> None:
    """Solo para pruebas."""
    with _candado:
        _memoria.clear()
