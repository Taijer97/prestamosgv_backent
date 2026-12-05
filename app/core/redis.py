"""Conexión a Redis (opcional).

Con REDIS_URL vacío el sistema funciona igual, pero los mensajes en vivo, la caché y los límites quedan dentro de
cada proceso: correcto para desarrollo con un solo proceso, no para producción con varios workers.
"""

import logging

import redis as redis_sync
import redis.asyncio as redis_async

from app.core.config import settings

log = logging.getLogger("gyv.redis")

_sync: redis_sync.Redis | None = None
_fabrica_async = None  # en pruebas se reemplaza por fakeredis


def cliente() -> redis_sync.Redis | None:
    """Cliente síncrono compartido (para los endpoints y el worker), o None si no hay Redis configurado."""
    global _sync
    if _sync is None and settings.REDIS_URL:
        _sync = redis_sync.Redis.from_url(settings.REDIS_URL, decode_responses=True,
                                          socket_timeout=3, socket_connect_timeout=3, health_check_interval=30)
    return _sync


def cliente_async() -> redis_async.Redis | None:
    """Nuevo cliente asíncrono (para escuchar el canal de eventos), o None si no hay Redis."""
    if _fabrica_async is not None:
        return _fabrica_async()
    if not settings.REDIS_URL:
        return None
    return redis_async.Redis.from_url(settings.REDIS_URL, decode_responses=True, health_check_interval=30)


def configurar(sincrono: redis_sync.Redis | None, fabrica_async=None) -> None:
    """Solo para pruebas: inyecta clientes (p. ej. fakeredis)."""
    global _sync, _fabrica_async
    _sync, _fabrica_async = sincrono, fabrica_async


def activo() -> bool:
    return cliente() is not None
