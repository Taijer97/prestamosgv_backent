"""Límite de peticiones HTTP atendidas a la vez por proceso (worker).

Los endpoints son síncronos: cada petición usa un hilo y una conexión del pool de la base. Si entran más peticiones
de las que caben en el pool, unas retienen conexión esperando un hilo libre y otras retienen hilo esperando
conexión, y todo se traba hasta el timeout del pool (errores 500). Con este límite, por debajo del tamaño del pool,
las peticiones de más esperan su turno en el event loop (sin hilo ni conexión) y se atienden en orden. Si la espera
pasa de ESPERA_MAXIMA_COLA segundos se responde 503 en vez de colgar al cliente.

Los WebSocket no pasan por aquí: son conexiones largas que solo usan la base un instante al validar el token.
"""

import asyncio
import json

from starlette.types import ASGIApp, Receive, Scope, Send


class LimiteConcurrencia:
    def __init__(self, app: ASGIApp, maximo: int, espera_maxima: float, excluir: tuple[str, ...] = ()):
        self.app = app
        self.maximo = maximo
        self.espera_maxima = espera_maxima
        self.excluir = excluir
        self._semaforo: asyncio.Semaphore | None = None  # se crea dentro del event loop

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or self.maximo <= 0 or scope["path"].startswith(self.excluir):
            await self.app(scope, receive, send)
            return
        if self._semaforo is None:
            self._semaforo = asyncio.Semaphore(self.maximo)
        try:
            await asyncio.wait_for(self._semaforo.acquire(), self.espera_maxima)
        except TimeoutError:
            await _ocupado(send)
            return
        try:
            await self.app(scope, receive, send)
        finally:
            self._semaforo.release()


async def _ocupado(send: Send) -> None:
    cuerpo = json.dumps({"detail": "El servidor está atendiendo muchas solicitudes. Intente de nuevo en unos segundos."},
                        ensure_ascii=False).encode()
    await send({"type": "http.response.start", "status": 503, "headers": [
        (b"content-type", b"application/json; charset=utf-8"),
        (b"content-length", str(len(cuerpo)).encode()),
        (b"retry-after", b"5"),
    ]})
    await send({"type": "http.response.body", "body": cuerpo})
