"""Hub de conexiones WebSocket de este proceso.

Cada proceso de la API mantiene sus propias conexiones. Los eventos llegan por Redis (canal `gyv:eventos`, así los
publica cualquier proceso: otro worker de la API o el proceso de tareas) o, sin Redis, directamente desde este
mismo proceso. El hub entrega a cada conexión solo los eventos dirigidos a ella (por usuario, permiso o sucursal).
"""

import asyncio
import json
import logging
from dataclasses import dataclass, field

from app.core import redis as conexion

log = logging.getLogger("gyv.tiempo_real")
CANAL = "gyv:eventos"
MAX_COLA = 200


@dataclass(eq=False)
class Conexion:
    usuario_id: int
    sucursales: set[int] | None  # sedes con acceso; None = todas
    permisos: set[str]
    cola: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(MAX_COLA))

    def recibe(self, evento: dict) -> bool:
        d = evento.get("destino") or {}
        if d.get("usuario_id") is not None and d["usuario_id"] != self.usuario_id:
            return False
        if d.get("excluir_usuario") == self.usuario_id:
            return False
        if d.get("permiso") and d["permiso"] not in self.permisos:
            return False
        if d.get("sucursal_id") is not None and self.sucursales is not None and d["sucursal_id"] not in self.sucursales:
            return False
        return True


class Hub:
    def __init__(self):
        self.conexiones: set[Conexion] = set()
        self.loop: asyncio.AbstractEventLoop | None = None
        self._escucha: asyncio.Task | None = None

    # ------------------------------------------------------------ ciclo de vida (lifespan de la app)
    async def iniciar(self) -> None:
        self.loop = asyncio.get_running_loop()
        if conexion.cliente_async() is not None:
            self._escucha = asyncio.create_task(self._escuchar_redis())

    async def detener(self) -> None:
        if self._escucha:
            self._escucha.cancel()
            try:
                await self._escucha
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self._escucha = None
        self.loop = None

    async def _escuchar_redis(self) -> None:
        espera = 1
        while True:
            r = conexion.cliente_async()
            try:
                async with r.pubsub() as ps:
                    await ps.subscribe(CANAL)
                    espera = 1
                    async for msg in ps.listen():
                        if msg.get("type") == "message":
                            try:
                                self.entregar(json.loads(msg["data"]))
                            except ValueError:
                                log.warning("Evento con formato inválido descartado")
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - Redis reiniciándose: se reintenta
                log.warning("Sin conexión al canal de eventos de Redis (%s); reintento en %ss", e, espera)
                await asyncio.sleep(espera)
                espera = min(espera * 2, 30)
            finally:
                try:
                    await r.aclose()
                except Exception:  # noqa: BLE001
                    pass

    # ------------------------------------------------------------ conexiones
    def agregar(self, c: Conexion) -> None:
        self.conexiones.add(c)

    def quitar(self, c: Conexion) -> None:
        self.conexiones.discard(c)

    def entregar(self, evento: dict) -> None:
        """Debe ejecutarse en el loop de este proceso."""
        for c in list(self.conexiones):
            if c.recibe(evento):
                try:
                    c.cola.put_nowait(evento)
                except asyncio.QueueFull:
                    log.warning("Cliente %s no lee sus eventos; se descarta uno", c.usuario_id)

    def entregar_desde_hilo(self, evento: dict) -> None:
        if self.loop is not None and not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self.entregar, evento)


hub = Hub()
