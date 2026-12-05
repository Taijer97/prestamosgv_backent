"""Autorización de supervisor a distancia.

El cajero pide la autorización desde su pantalla; los supervisores conectados (con el permiso y de la misma
sucursal) la reciben en vivo y la aprueban o rechazan desde su sesión, sin escribir su clave en la PC del cajero.

Seguridad:
- La solicitud queda ligada a la operación exacta: tipo, registro (empeño/préstamo) y monto del descuento. Si el
  cajero cambia el monto, la autorización ya no sirve.
- Es de un solo uso y vence a los SEGUNDOS_AUTORIZACION. Si la operación falla, se libera para reintentar.
- Solo la usa quien la pidió; el supervisor no puede autorizarse a sí mismo y debe seguir teniendo el permiso.
- Se guarda en Redis (compartido entre procesos) y cada decisión queda en la bitácora.
"""

import uuid
from datetime import timedelta
from decimal import Decimal

from fastapi import HTTPException, Request
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.tiempo import ahora
from app.models import Usuario
from app.services import almacen, eventos
from app.services.auditoria import registrar

OPERACIONES = {
    "EMPENO_PAGO": ("empenos.descuento", "Descuento en pago de empeño"),
    "PRESTAMO_PAGO": ("prestamos.descuento", "Descuento de mora en préstamo"),
    "VENTA": ("inventario.descuento", "Venta bajo el precio mínimo"),
    "EMPENO_ENTREGA": ("empenos.entrega_voluntaria", "Entrega voluntaria de empeño"),
}
PREFIJO = "autorizacion:"


def _clave(solicitud_id: str) -> str:
    return PREFIJO + solicitud_id


def _monto(valor) -> str:
    return str(Decimal(str(valor)).quantize(Decimal("0.01")))


def _persona(u: Usuario) -> dict:
    return {"id": u.id, "nombre": u.nombre_completo}


def obtener(solicitud_id: str) -> dict | None:
    if not solicitud_id or len(solicitud_id) != 32 or not solicitud_id.isalnum():
        return None
    return almacen.obtener_json(_clave(solicitud_id))


def _guardar(s: dict) -> None:
    almacen.guardar_json(_clave(s["id"]), s, settings.SEGUNDOS_AUTORIZACION)


def _destino_supervisores(s: dict) -> dict:
    return {"permiso": s["permiso"], "sucursal_id": s["sucursal_id"], "excluir_usuario": s["solicitante"]["id"]}


def crear(actual: Usuario, operacion: str, referencia_id: int | None, monto, descripcion: str) -> dict:
    if operacion not in OPERACIONES:
        raise HTTPException(400, "Operación no válida")
    permiso, titulo = OPERACIONES[operacion]
    if actual.tiene_permiso(permiso):
        raise HTTPException(400, "Usted mismo tiene permiso para autorizar esta operación")
    momento = ahora()
    s = {
        "id": uuid.uuid4().hex, "permiso": permiso, "operacion": operacion, "titulo": titulo,
        "referencia_id": referencia_id, "monto": _monto(monto), "descripcion": descripcion.strip()[:300],
        "solicitante": _persona(actual), "sucursal_id": actual.sede_activa_id, "estado": "PENDIENTE",
        "creada": momento.isoformat(),
        "vence": (momento + timedelta(seconds=settings.SEGUNDOS_AUTORIZACION)).isoformat(),
        "resuelta_por": None, "motivo": None,
    }
    _guardar(s)
    eventos.publicar({"tipo": "autorizacion_solicitada", "solicitud": s, "destino": _destino_supervisores(s)})
    return s


def puede_ver(usuario: Usuario, s: dict) -> bool:
    return s["solicitante"]["id"] == usuario.id or usuario.tiene_permiso(s["permiso"])


def _atiende_sede(usuario: Usuario, s: dict) -> bool:
    sedes = usuario.sedes_con_acceso()
    return sedes is None or s["sucursal_id"] is None or s["sucursal_id"] in sedes


def pendientes(usuario: Usuario) -> list[dict]:
    """Solicitudes que este usuario puede resolver ahora (para quien se conecta después de que se pidieron)."""
    lista = []
    for clave in almacen.claves(PREFIJO):
        if clave.count(":") != 1:
            continue  # candados ":resuelta" / ":usada"
        s = almacen.obtener_json(clave)
        if (s and s["estado"] == "PENDIENTE" and usuario.tiene_permiso(s["permiso"])
                and s["solicitante"]["id"] != usuario.id
                and _atiende_sede(usuario, s)):
            lista.append(s)
    return sorted(lista, key=lambda s: s["creada"])


def resolver(db: Session, request: Request, supervisor: Usuario, solicitud_id: str, aprobar: bool,
             motivo: str | None) -> dict:
    s = obtener(solicitud_id)
    if s is None:
        raise HTTPException(404, "La solicitud no existe o ya venció")
    if not supervisor.tiene_permiso(s["permiso"]):
        raise HTTPException(403, "No tiene permiso para autorizar esta operación")
    if s["solicitante"]["id"] == supervisor.id:
        raise HTTPException(403, "No puede autorizar su propia solicitud")
    if not _atiende_sede(supervisor, s):
        raise HTTPException(403, "La solicitud es de una sede en la que usted no trabaja")
    if s["estado"] != "PENDIENTE" or not almacen.guardar_si_no_existe(
            _clave(solicitud_id) + ":resuelta", str(supervisor.id), settings.SEGUNDOS_AUTORIZACION):
        raise HTTPException(409, "Esta solicitud ya fue atendida")
    s.update(estado="APROBADA" if aprobar else "RECHAZADA", resuelta_por=_persona(supervisor),
             motivo=(motivo or "").strip()[:200] or None)
    _guardar(s)
    registrar(db, request=request, usuario=supervisor,
              accion="AUTORIZACION_REMOTA" if aprobar else "AUTORIZACION_RECHAZADA",
              entidad=s["permiso"].split(".")[0], entidad_id=s["referencia_id"],
              descripcion=(f"{s['titulo']} de S/ {s['monto']} pedido por {s['solicitante']['nombre']}: "
                           f"{s['descripcion']}" + (f" · {s['motivo']}" if s["motivo"] else ""))[:500])
    db.commit()
    eventos.publicar({"tipo": "autorizacion_resuelta", "solicitud": s,
                      "destino": {"usuario_id": s["solicitante"]["id"]}})
    eventos.publicar({"tipo": "autorizacion_cerrada", "solicitud": s, "destino": _destino_supervisores(s)})
    return s


def cancelar(actual: Usuario, solicitud_id: str) -> dict:
    s = obtener(solicitud_id)
    if s is None:
        raise HTTPException(404, "La solicitud no existe o ya venció")
    if s["solicitante"]["id"] != actual.id:
        raise HTTPException(403, "Solo quien la pidió puede cancelarla")
    if s["estado"] == "PENDIENTE":
        s["estado"] = "CANCELADA"
        _guardar(s)
        eventos.publicar({"tipo": "autorizacion_cerrada", "solicitud": s, "destino": _destino_supervisores(s)})
    return s


def consumir(db: Session, actual: Usuario, solicitud_id: str, permiso: str, operacion: str | None,
             referencia_id: int | None, monto) -> Usuario:
    """Valida que la autorización aprobada corresponde a esta operación y la marca como usada."""
    s = obtener(solicitud_id)
    if s is None:
        raise HTTPException(403, "La autorización no existe o ya venció. Solicítela de nuevo.")
    if s["solicitante"]["id"] != actual.id:
        raise HTTPException(403, "La autorización fue pedida por otro usuario")
    if s["estado"] != "APROBADA":
        raise HTTPException(403, "El supervisor no aprobó esta operación")
    if (s["permiso"] != permiso or (operacion and s["operacion"] != operacion)
            or s["referencia_id"] != referencia_id or (monto is not None and s["monto"] != _monto(monto))):
        raise HTTPException(403, "La autorización no corresponde a esta operación (¿cambió el monto?). Solicítela de nuevo.")
    candado = _clave(solicitud_id) + ":usada"
    if not almacen.guardar_si_no_existe(candado, "1", settings.SEGUNDOS_AUTORIZACION):
        raise HTTPException(409, "Esta autorización ya se usó")
    eventos.al_revertir(db, lambda: almacen.borrar(candado))  # si la operación falla, se puede reintentar
    sup = db.get(Usuario, s["resuelta_por"]["id"])
    if sup is None or not sup.activo or not sup.tiene_permiso(permiso):
        raise HTTPException(403, "El supervisor que autorizó ya no tiene ese permiso")
    return sup
