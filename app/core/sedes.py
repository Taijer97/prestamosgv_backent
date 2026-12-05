"""Sede activa de cada petición.

El frontend envía la sede elegida en la cabecera `X-Sede` (id de la sede, o `todas` para la vista consolidada).
Sin cabecera se usa la sede principal del usuario. El servidor valida que el usuario tenga acceso:
- Sus sedes asignadas (`usuario_sucursales`, la principal incluida), o
- Cualquier sede activa si tiene el permiso `sucursales.todas`, que además habilita la vista `todas`.

En la vista `todas` se puede consultar (listas, panel, reportes de todas las sedes juntas) pero no registrar
operaciones: para eso hay que elegir una sede.
"""

import re

from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Sucursal, Usuario

CABECERA = "x-sede"
TODAS = "todas"

# Escrituras bloqueadas en la vista de todas las sedes (rutas bajo /api/v1). Clientes, usuarios, configuración y
# catálogos son comunes a todas las sedes; aprobar o rechazar una solicitud de autorización también se permite.
_OPERACIONES = re.compile(
    r"^/api/v1/(empenos|prestamos(?!/simular$)|caja|ventas|apartados|compras|gastos|inventario|comprobantes"
    r"|notificaciones(?!/plantillas/)|autorizaciones$)"
)
MENSAJE_ELEGIR_SEDE = "Está viendo todas las sedes: elija una sede en la barra superior para registrar operaciones."


def sedes_disponibles(db: Session, usuario: Usuario) -> list[Sucursal]:
    """Sedes activas en las que puede trabajar el usuario, por nombre."""
    if usuario.puede_todas_las_sedes():
        return list(db.scalars(select(Sucursal).where(Sucursal.activa.is_(True)).order_by(Sucursal.nombre)))
    ids = usuario.ids_sedes_asignadas()
    sedes = [s for s in usuario.sedes if s.id in ids]
    if usuario.sucursal is not None and usuario.sucursal.id in ids and usuario.sucursal not in sedes:
        sedes.append(usuario.sucursal)
    return sorted(sedes, key=lambda s: s.nombre)


def fijar_sede(db: Session, request: Request, usuario: Usuario) -> None:
    """Fija usuario.sede_activa_id / usuario.todas_las_sedes según la cabecera X-Sede."""
    valor = (request.headers.get(CABECERA) or "").strip().lower()
    usuario.todas_las_sedes = False
    if valor == TODAS:
        if not usuario.puede_todas_las_sedes():
            raise HTTPException(403, "No tiene acceso a la vista de todas las sedes", headers={"X-Sede-Invalida": "1"})
        usuario.sede_activa_id = None
        usuario.todas_las_sedes = True
        if request.method not in ("GET", "HEAD", "OPTIONS") and _OPERACIONES.match(request.url.path):
            raise HTTPException(409, MENSAJE_ELEGIR_SEDE)
        return
    if not valor:
        usuario.sede_activa_id = usuario.sucursal_id
        return
    sede_id = int(valor) if valor.isdigit() else None
    permitida = sede_id is not None and (
        sede_id in usuario.ids_sedes_asignadas()
        or (usuario.puede_todas_las_sedes() and db.scalar(
            select(Sucursal.id).where(Sucursal.id == sede_id, Sucursal.activa.is_(True))) is not None)
    )
    if not permitida:
        raise HTTPException(403, "No tiene acceso a la sede elegida", headers={"X-Sede-Invalida": "1"})
    usuario.sede_activa_id = sede_id


def sede_para_operar(usuario: Usuario) -> int:
    """Sede donde se registra una operación nueva."""
    if usuario.sede_activa_id is None:
        if usuario.todas_las_sedes:
            raise HTTPException(409, MENSAJE_ELEGIR_SEDE)
        raise HTTPException(400, "Su usuario no tiene sede asignada")
    return usuario.sede_activa_id


def en_sede(usuario: Usuario, columna) -> list:
    """Condiciones para filtrar una consulta por la sede activa: `select(...).where(*en_sede(u, M.sucursal_id))`.

    En la vista de todas las sedes no filtra. Sin sede (usuario sin sede asignada) no devuelve nada.
    """
    if usuario.todas_las_sedes:
        return []
    return [columna == usuario.sede_activa_id]


def en_sede_de(usuario: Usuario, columna_fk, modelo) -> list:
    """Como `en_sede` para tablas sin sucursal propia (p. ej. pagos): filtra por la sede del registro padre.

    `en_sede_de(u, PagoEmpeno.empeno_id, Empeno)` → pagos de empeños de la sede activa.
    """
    if usuario.todas_las_sedes:
        return []
    return [columna_fk.in_(select(modelo.id).where(modelo.sucursal_id == usuario.sede_activa_id))]


def exigir_misma_sede(db: Session, usuario: Usuario, sucursal_id: int, que: str = "Este registro") -> None:
    """El registro debe ser de la sede activa (en la vista de todas las sedes se puede consultar cualquiera)."""
    if usuario.todas_las_sedes or sucursal_id == usuario.sede_activa_id:
        return
    sede = db.get(Sucursal, sucursal_id)
    nombre = sede.nombre if sede else "otra sede"
    raise HTTPException(403, f"{que} es de la sede {nombre}. Cámbiese a esa sede para verlo u operarlo.")
