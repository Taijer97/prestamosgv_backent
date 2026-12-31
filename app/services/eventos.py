"""Eventos en vivo: qué cambió y avisos para los usuarios.

- Cambios: cada vez que se confirma (commit) una transacción, se detecta qué tablas cambiaron y se avisa a las
  pantallas abiertas qué datos recargar (empeños, caja, dashboard…). No viaja información del negocio, solo los
  nombres de los datos a refrescar, así que llega a todos los usuarios conectados.
- Avisos: mensajes para usuarios concretos (por permiso, sucursal o usuario). Se encolan en la sesión con `aviso()`
  y se publican solo si la transacción se confirma (si falla, no se avisa nada).
- Con Redis se publican en el canal `gyv:eventos` y los reciben todos los procesos; sin Redis, solo este proceso.
"""

import json
import logging
from itertools import chain

import redis
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.core import redis as conexion
from app.core.tiempo import ahora
from app.services.tiempo_real import CANAL, hub

log = logging.getLogger("gyv.eventos")

# Tabla modificada → claves de datos del frontend que deben recargarse
RECURSOS_POR_TABLA: dict[str, tuple[str, ...]] = {
    "empenos": ("empenos", "empeno", "dashboard", "cliente", "notificaciones"),
    "empeno_articulos": ("empenos", "empeno"),
    "empeno_articulo_fotos": ("empeno",),
    "empeno_pagos": ("empenos", "empeno", "dashboard", "caja-actual", "resultado"),
    "prestamos": ("prestamos", "prestamo", "dashboard", "cliente", "evaluacion"),
    "prestamo_avales": ("prestamo",),
    "prestamo_cuotas": ("prestamos", "prestamo", "dashboard"),
    "prestamo_pagos": ("prestamos", "prestamo", "dashboard", "caja-actual", "resultado"),
    "caja_sesiones": ("caja-actual", "caja-sesiones", "dashboard"),
    "caja_movimientos": ("caja-actual", "caja-sesiones", "dashboard"),
    "clientes": ("clientes", "cliente"),
    "cliente_referencias": ("cliente",),
    "inventario": ("inventario",),
    "inventario_fotos": ("inventario",),
    "ventas": ("ventas", "inventario", "dashboard", "caja-actual", "resultado"),
    "apartados": ("apartados", "apartado", "inventario"),
    "apartado_pagos": ("apartados", "apartado", "caja-actual"),
    "compras": ("compras", "inventario", "caja-actual"),
    "gastos": ("gastos", "resultado", "caja-actual"),
    "notificaciones": ("notificaciones",),
    "plantillas_mensaje": ("plantillas",),
    "comprobantes": ("comprobantes", "ventas"),
    "parametros": ("parametros",),
    "empresa": ("empresa",),
    "sucursales": ("sucursales",),
    "categorias": ("categorias",),
    "productos_prestamo": ("productos-prestamo",),
    "metodos_pago": ("metodos-pago",),
    "usuarios": ("usuarios",),
    "roles": ("roles",),
    "ajustes_desarrollo": ("desarrollo",),
    "tickets_soporte": ("tickets",),
    "ticket_respuestas": ("tickets",),
}

_CAMBIOS = "gyv_cambios"
_PENDIENTES = "gyv_eventos"
_AL_CONFIRMAR = "gyv_al_confirmar"
_AL_REVERTIR = "gyv_al_revertir"


# ---------------------------------------------------------------- publicar
def publicar(evento: dict) -> None:
    """Envía un evento ya (sin esperar a una transacción). No falla nunca: un aviso perdido no detiene la operación."""
    evento.setdefault("fecha", ahora().isoformat())
    r = conexion.cliente()
    if r is not None:
        try:
            r.publish(CANAL, json.dumps(evento, default=str, ensure_ascii=False))
            return
        except redis.RedisError as e:
            log.warning("No se pudo publicar en Redis (%s); se entrega solo en este proceso", e)
    hub.entregar_desde_hilo(evento)


def emitir(db: Session, evento: dict) -> None:
    """Publica el evento cuando la transacción de `db` se confirme."""
    db.info.setdefault(_PENDIENTES, []).append(evento)


def aviso(db: Session, titulo: str, mensaje: str, *, nivel: str = "info", enlace: str | None = None,
          permiso: str | None = None, usuario_id: int | None = None, sucursal_id: int | None = None,
          excluir_usuario: int | None = None) -> None:
    """Aviso emergente (toast) para quienes correspondan. nivel: info | exito | alerta."""
    emitir(db, {
        "tipo": "aviso", "titulo": titulo, "mensaje": mensaje, "nivel": nivel, "enlace": enlace,
        "destino": {"permiso": permiso, "usuario_id": usuario_id, "sucursal_id": sucursal_id,
                    "excluir_usuario": excluir_usuario},
    })


def al_confirmar(db: Session, funcion) -> None:
    """Ejecuta `funcion()` después del commit (p. ej. invalidar una caché)."""
    db.info.setdefault(_AL_CONFIRMAR, []).append(funcion)


def al_revertir(db: Session, funcion) -> None:
    """Ejecuta `funcion()` si la transacción se revierte (p. ej. liberar un candado tomado durante la operación)."""
    db.info.setdefault(_AL_REVERTIR, []).append(funcion)


# ---------------------------------------------------------------- enganche con SQLAlchemy
@event.listens_for(Session, "after_flush")
def _registrar_cambios(session: Session, _contexto) -> None:
    recursos: set[str] = session.info.setdefault(_CAMBIOS, set())
    for obj in chain(session.new, session.dirty, session.deleted):
        tabla = getattr(obj, "__tablename__", None)
        if tabla not in RECURSOS_POR_TABLA:
            continue
        if obj in session.dirty and not session.is_modified(obj, include_collections=False):
            continue
        recursos.update(RECURSOS_POR_TABLA[tabla])
        if tabla == "parametros":
            from app.services import parametros

            al_confirmar(session, parametros.invalidar)


@event.listens_for(Session, "after_commit")
def _publicar_confirmados(session: Session) -> None:
    recursos = session.info.pop(_CAMBIOS, None)
    pendientes = session.info.pop(_PENDIENTES, [])
    funciones = session.info.pop(_AL_CONFIRMAR, [])
    session.info.pop(_AL_REVERTIR, None)
    for f in dict.fromkeys(funciones):
        try:
            f()
        except Exception:  # noqa: BLE001
            log.exception("Error en una tarea posterior al commit")
    if recursos:
        publicar({"tipo": "cambio", "recursos": sorted(recursos)})
    for e in pendientes:
        publicar(e)


@event.listens_for(Session, "after_transaction_end")
def _fin_de_transaccion(session: Session, transaccion) -> None:
    # Cerrar la sesión sin commit (p. ej. el endpoint lanzó un error) no dispara after_rollback: se revierte aquí.
    # Tras un commit, las listas ya se vaciaron en _publicar_confirmados.
    if transaccion.parent is None:
        _descartar(session)


@event.listens_for(Session, "after_rollback")
def _descartar(session: Session) -> None:
    for clave in (_CAMBIOS, _PENDIENTES, _AL_CONFIRMAR):
        session.info.pop(clave, None)
    for f in session.info.pop(_AL_REVERTIR, []):
        try:
            f()
        except Exception:  # noqa: BLE001
            log.exception("Error al revertir")
