"""Recordatorios por WhatsApp.

Dos modos (parámetro `whatsapp_modo`):
- ENLACE: el sistema prepara el mensaje y el cajero lo envía con un clic (abre WhatsApp con el texto listo).
  No requiere cuenta empresarial ni costos.
- API: envío automático con WhatsApp Cloud API (Meta). Requiere WHATSAPP_TOKEN y WHATSAPP_PHONE_NUMBER_ID en el
  servidor y una plantilla aprobada por Meta por cada tipo, con 4 variables en este orden:
  {{1}} cliente, {{2}} código, {{3}} fecha, {{4}} monto.
"""

import re
from datetime import date, timedelta
from decimal import Decimal
from urllib.parse import quote

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.tiempo import ahora
from app.models import Apartado, Empeno, Empresa, Notificacion, Parametro, PlantillaMensaje, Prestamo
from app.services import prestamos as svc_prestamos
from app.services.calculo import fecha_limite_gracia
from app.services.empenos import liquidacion
from app.services import parametros

ORDEN_VARIABLES = ["cliente", "codigo", "fecha", "monto"]
MAX_INTENTOS = 3


def _param(db: Session, clave: str, defecto: str) -> str:
    return parametros.valor(db, clave, defecto)


def telefono_internacional(telefono: str | None) -> str | None:
    """Normaliza a formato 51XXXXXXXXX. Acepta celulares peruanos de 9 dígitos o números con código de país."""
    if not telefono:
        return None
    digitos = re.sub(r"\D", "", telefono)
    if len(digitos) == 9 and digitos.startswith("9"):
        return "51" + digitos
    if len(digitos) == 11 and digitos.startswith("519"):
        return digitos
    if 10 <= len(digitos) <= 15 and not digitos.startswith("0"):
        return digitos  # número extranjero con código de país
    return None


def enlace_whatsapp(n: Notificacion) -> str | None:
    tel = telefono_internacional(n.telefono)
    return f"https://wa.me/{tel}?text={quote(n.mensaje)}" if tel else None


def _soles(v: Decimal) -> str:
    return f"S/ {Decimal(v):,.2f}"


def _fecha(d: date) -> str:
    return d.strftime("%d/%m/%Y")


def _crear(db: Session, plantillas: dict[str, PlantillaMensaje], empresa: Empresa, *, tipo: str, entidad: str,
           entidad_id: int, clave: str, sucursal_id: int, cliente, codigo: str, fecha: date, monto: Decimal) -> bool:
    plantilla = plantillas.get(tipo)
    if plantilla is None or not plantilla.activa:
        return False
    existe = db.scalar(select(Notificacion.id).where(
        Notificacion.tipo == tipo, Notificacion.entidad == entidad, Notificacion.entidad_id == entidad_id,
        Notificacion.clave == clave))
    if existe:
        return False
    variables = {
        "cliente": (cliente.nombres or cliente.nombre_completo).split()[0].capitalize(),
        "codigo": codigo, "fecha": _fecha(fecha), "monto": _soles(monto),
        "empresa": empresa.nombre_comercial, "telefono": empresa.telefono or "",
    }
    try:
        mensaje = plantilla.texto.format(**variables).strip()
    except (KeyError, IndexError, ValueError):
        mensaje = plantilla.texto
    tel = cliente.telefono
    n = Notificacion(tipo=tipo, entidad=entidad, entidad_id=entidad_id, clave=clave, sucursal_id=sucursal_id,
                     cliente_id=cliente.id, telefono=tel, mensaje=mensaje, variables=variables)
    if not telefono_internacional(tel):
        n.estado = "OMITIDO"
        n.error = "El cliente no tiene un celular válido registrado"
    try:
        with db.begin_nested():  # punto de guardado: un duplicado no deshace lo ya generado
            db.add(n)
            db.flush()
    except IntegrityError:  # otro proceso lo creó en paralelo
        return False
    return True


def generar(db: Session, hoy: date | None = None) -> int:
    """Crea los recordatorios del día que aún no existan. Idempotente."""
    if _param(db, "whatsapp_activo", "false") != "true":
        return 0
    hoy = hoy or ahora().date()
    empresa = db.get(Empresa, 1)
    plantillas = {p.tipo: p for p in db.scalars(select(PlantillaMensaje))}
    d_emp = int(_param(db, "recordatorio_empeno_dias_antes", "3"))
    d_cuota = int(_param(db, "recordatorio_cuota_dias_antes", "1"))
    d_apar = int(_param(db, "recordatorio_apartado_dias_antes", "3"))
    creadas = 0

    for e in db.scalars(select(Empeno).where(Empeno.estado == "VIGENTE",
                                             Empeno.fecha_vencimiento.between(hoy, hoy + timedelta(days=d_emp)))):
        liq = liquidacion(e, e.fecha_vencimiento)
        creadas += _crear(db, plantillas, empresa, tipo="EMPENO_POR_VENCER", entidad="empenos", entidad_id=e.id,
                          clave=e.fecha_vencimiento.isoformat(), sucursal_id=e.sucursal_id, cliente=e.cliente,
                          codigo=e.codigo, fecha=e.fecha_vencimiento, monto=liq.minimo_refrendo)
    for e in db.scalars(select(Empeno).where(Empeno.estado == "VENCIDO")):
        liq = liquidacion(e, hoy)
        creadas += _crear(db, plantillas, empresa, tipo="EMPENO_VENCIDO", entidad="empenos", entidad_id=e.id,
                          clave="gracia-" + e.fecha_vencimiento.isoformat(), sucursal_id=e.sucursal_id,
                          cliente=e.cliente, codigo=e.codigo,
                          fecha=fecha_limite_gracia(e.fecha_vencimiento, e.dias_gracia), monto=liq.minimo_refrendo)

    for p in db.scalars(select(Prestamo).where(Prestamo.estado == "VIGENTE")):
        d = svc_prestamos.deuda(p, hoy)
        if d.cuotas_vencidas:
            mas_antigua = next(x for x in d.cuotas if x.vencida and x.cuota.estado != "PAGADA")
            creadas += _crear(db, plantillas, empresa, tipo="CUOTA_VENCIDA", entidad="prestamos", entidad_id=p.id,
                              clave=f"vencida-{mas_antigua.cuota.numero}", sucursal_id=p.sucursal_id,
                              cliente=p.cliente, codigo=p.codigo, fecha=mas_antigua.cuota.fecha_vencimiento,
                              monto=d.total_vencido)
        elif d.proxima_fecha and d.proxima_fecha <= hoy + timedelta(days=d_cuota):
            creadas += _crear(db, plantillas, empresa, tipo="CUOTA_POR_VENCER", entidad="prestamos", entidad_id=p.id,
                              clave=f"cuota-{d.proxima_cuota}", sucursal_id=p.sucursal_id, cliente=p.cliente,
                              codigo=p.codigo, fecha=d.proxima_fecha, monto=d.proxima_monto)

    for a in db.scalars(select(Apartado).where(Apartado.estado == "VIGENTE",
                                               Apartado.fecha_limite.between(hoy, hoy + timedelta(days=d_apar)))):
        creadas += _crear(db, plantillas, empresa, tipo="APARTADO_POR_VENCER", entidad="apartados", entidad_id=a.id,
                          clave=a.fecha_limite.isoformat(), sucursal_id=a.sucursal_id, cliente=a.cliente,
                          codigo=a.codigo, fecha=a.fecha_limite, monto=a.saldo)
    if creadas:
        from app.services import eventos

        plural = "s" if creadas != 1 else ""
        eventos.aviso(db, "Recordatorios de WhatsApp", f"{creadas} recordatorio{plural} listo{plural} para enviar",
                      enlace="/recordatorios", permiso="notificaciones.enviar")
    db.commit()
    return creadas


# ---------------------------------------------------------------- envío por API
def api_configurada() -> bool:
    return bool(settings.WHATSAPP_TOKEN and settings.WHATSAPP_PHONE_NUMBER_ID)


def _enviar_api(n: Notificacion, plantilla: PlantillaMensaje, cliente_http: httpx.Client) -> str:
    if not plantilla.plantilla_meta:
        raise ValueError(f"Falta el nombre de la plantilla de Meta para '{plantilla.nombre}'")
    cuerpo = {
        "messaging_product": "whatsapp",
        "to": telefono_internacional(n.telefono),
        "type": "template",
        "template": {
            "name": plantilla.plantilla_meta,
            "language": {"code": plantilla.idioma_meta},
            "components": [{"type": "body", "parameters": [
                {"type": "text", "text": str(n.variables.get(v, ""))} for v in ORDEN_VARIABLES]}],
        },
    }
    url = f"https://graph.facebook.com/{settings.WHATSAPP_API_VERSION}/{settings.WHATSAPP_PHONE_NUMBER_ID}/messages"
    r = cliente_http.post(url, json=cuerpo, headers={"Authorization": f"Bearer {settings.WHATSAPP_TOKEN}"})
    datos = r.json() if r.content else {}
    if r.status_code >= 400:
        raise ValueError(datos.get("error", {}).get("message") or f"HTTP {r.status_code}")
    return (datos.get("messages") or [{}])[0].get("id", "")


def enviar_pendientes(db: Session, cliente_http: httpx.Client | None = None) -> dict:
    """Envía por API los recordatorios pendientes (solo en modo API)."""
    if _param(db, "whatsapp_modo", "ENLACE") != "API" or not api_configurada():
        return {"enviados": 0, "errores": 0}
    plantillas = {p.tipo: p for p in db.scalars(select(PlantillaMensaje))}
    pendientes = db.scalars(select(Notificacion).where(
        Notificacion.estado.in_(("PENDIENTE", "ERROR")), Notificacion.intentos < MAX_INTENTOS)).all()
    enviados = errores = 0
    propio = cliente_http is None
    cliente_http = cliente_http or httpx.Client(timeout=20)
    try:
        for n in pendientes:
            n.intentos += 1
            n.canal = "API"
            try:
                n.id_externo = _enviar_api(n, plantillas[n.tipo], cliente_http)
                n.estado = "ENVIADO"
                n.enviado_en = ahora()
                n.error = None
                enviados += 1
            except (ValueError, KeyError, httpx.HTTPError) as exc:
                n.estado = "ERROR"
                n.error = str(exc)[:500]
                errores += 1
            db.commit()
    finally:
        if propio:
            cliente_http.close()
    return {"enviados": enviados, "errores": errores}
