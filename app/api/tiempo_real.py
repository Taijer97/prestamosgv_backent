"""WebSocket de eventos en vivo: /api/v1/ws

Protocolo (JSON):
1. El cliente se conecta y envía {"tipo": "auth", "token": "<JWT>"} dentro de 10 s (el token no va en la URL para
   que no quede en los registros del servidor ni del proxy).
2. El servidor responde {"tipo": "listo", "redis": bool} y desde entonces envía eventos:
   - {"tipo": "cambio", "recursos": [...]}: datos que la pantalla debe recargar.
   - {"tipo": "aviso", "titulo", "mensaje", "nivel", "enlace"}: aviso emergente.
   - {"tipo": "autorizacion_solicitada" | "autorizacion_resuelta" | "autorizacion_cerrada", "solicitud": {...}}
   - {"tipo": "ping"} cada 25 s si no hubo eventos (mantiene viva la conexión a través de proxies).
3. Cada ping se vuelve a validar la sesión: si el usuario cerró sesión, cambió su clave o fue desactivado,
   la conexión se cierra con el código 4401.
"""

import asyncio
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from starlette.concurrency import run_in_threadpool

from app.core import redis as conexion
from app.core.database import get_db
from app.core.security import decodificar_token
from app.models import Usuario
from app.services.tiempo_real import Conexion, hub

router = APIRouter(tags=["Tiempo real"])
log = logging.getLogger("gyv.ws")

SESION_INVALIDA = 4401
SEGUNDOS_PING = 25
SEGUNDOS_AUTH = 10


def _validar(websocket: WebSocket, token: str) -> tuple[int, set[int] | None, set[str]] | None:
    """(usuario_id, sedes con acceso o None = todas, permisos) si el token sigue siendo válido. Usa una sesión corta de BD."""
    payload = decodificar_token(token or "")
    if not payload or not str(payload.get("sub", "")).isdigit():
        return None
    fabrica = websocket.app.dependency_overrides.get(get_db, get_db)  # las pruebas usan su propia BD
    generador = fabrica()
    db = next(generador)
    try:
        u = db.get(Usuario, int(payload["sub"]))
        if u is None or not u.activo or payload.get("tv") != u.token_version:
            return None
        return u.id, u.sedes_con_acceso(), u.codigos_permiso()
    finally:
        generador.close()


@router.websocket("/ws")
async def eventos_en_vivo(websocket: WebSocket):
    await websocket.accept()
    try:
        inicio = await asyncio.wait_for(websocket.receive_json(), SEGUNDOS_AUTH)
    except (asyncio.TimeoutError, WebSocketDisconnect, ValueError, KeyError):
        await _cerrar(websocket, SESION_INVALIDA)
        return
    token = inicio.get("token") if isinstance(inicio, dict) and inicio.get("tipo") == "auth" else None
    datos = await run_in_threadpool(_validar, websocket, token) if token else None
    if datos is None:
        await _cerrar(websocket, SESION_INVALIDA)
        return

    con = Conexion(usuario_id=datos[0], sucursales=datos[1], permisos=datos[2])
    hub.agregar(con)
    try:
        await websocket.send_json({"tipo": "listo", "redis": conexion.activo()})
        envio = asyncio.create_task(_enviar(websocket, con, token))
        lectura = asyncio.create_task(_leer(websocket))
        hechas, pendientes = await asyncio.wait({envio, lectura}, return_when=asyncio.FIRST_COMPLETED)
        for t in pendientes:
            t.cancel()
        for t in hechas:
            if t is envio and not t.cancelled() and t.result() == SESION_INVALIDA:
                await _cerrar(websocket, SESION_INVALIDA)
    except WebSocketDisconnect:
        pass
    finally:
        hub.quitar(con)


async def _enviar(websocket: WebSocket, con: Conexion, token: str) -> int | None:
    while True:
        try:
            evento = await asyncio.wait_for(con.cola.get(), SEGUNDOS_PING)
        except asyncio.TimeoutError:
            datos = await run_in_threadpool(_validar, websocket, token)
            if datos is None:
                return SESION_INVALIDA
            con.sucursales, con.permisos = datos[1], datos[2]  # el rol o sus sedes pudieron cambiar
            evento = {"tipo": "ping"}
        try:
            await websocket.send_json({k: v for k, v in evento.items() if k != "destino"})
        except (WebSocketDisconnect, RuntimeError):
            return None


async def _leer(websocket: WebSocket) -> None:
    """El cliente solo envía pings; lo importante es detectar que se desconectó."""
    try:
        while True:
            await websocket.receive_text()
    except (WebSocketDisconnect, RuntimeError):
        return


async def _cerrar(websocket: WebSocket, codigo: int) -> None:
    try:
        await websocket.close(codigo)
    except RuntimeError:
        pass
