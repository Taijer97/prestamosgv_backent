from datetime import date, datetime
from decimal import Decimal
from typing import Any

from fastapi import Request
from sqlalchemy import inspect
from sqlalchemy.orm import Session

from app.models import Bitacora, Usuario

CAMPOS_EXCLUIDOS = {"password_hash", "token_version", "intentos_fallidos", "creado_en", "actualizado_en"}


def _serializar(valor: Any) -> Any:
    if isinstance(valor, (datetime, date)):
        return valor.isoformat()
    if isinstance(valor, Decimal):
        return str(valor)
    return valor


def snapshot(obj: Any) -> dict:
    """Valores de las columnas de un modelo, listos para guardar como JSON."""
    return {
        c.key: _serializar(getattr(obj, c.key))
        for c in inspect(obj).mapper.column_attrs
        if c.key not in CAMPOS_EXCLUIDOS
    }


def diferencias(antes: dict, despues: dict) -> tuple[dict, dict]:
    """Solo los campos que cambiaron."""
    claves = {k for k in despues if antes.get(k) != despues.get(k)}
    return {k: antes.get(k) for k in claves}, {k: despues.get(k) for k in claves}


def registrar(
    db: Session,
    *,
    request: Request | None,
    usuario: Usuario | None,
    accion: str,
    entidad: str,
    entidad_id: Any = None,
    descripcion: str | None = None,
    antes: dict | None = None,
    despues: dict | None = None,
) -> None:
    """Agrega un registro a la bitácora. El commit lo hace quien llama (misma transacción)."""
    ip = ua = None
    if request is not None:
        reenviada = request.headers.get("x-forwarded-for")
        ip = reenviada.split(",")[0].strip() if reenviada else (request.client.host if request.client else None)
        ua = (request.headers.get("user-agent") or "")[:255] or None
    db.add(
        Bitacora(
            usuario_id=usuario.id if usuario else None,
            sucursal_id=(usuario.sede_activa_id or usuario.sucursal_id) if usuario else None,
            accion=accion,
            entidad=entidad,
            entidad_id=str(entidad_id) if entidad_id is not None else None,
            descripcion=descripcion[:300] if descripcion else None,
            datos_antes=antes or None,
            datos_despues=despues or None,
            ip=ip,
            user_agent=ua,
        )
    )
