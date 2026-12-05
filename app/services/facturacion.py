"""Comprobantes electrónicos (boleta/factura) a través de un proveedor autorizado por SUNAT.

Implementado: Nubefact (API JSON). La ruta y el token se obtienen en el panel de Nubefact y se configuran como
variables de entorno NUBEFACT_RUTA y NUBEFACT_TOKEN. Antes de producción, pruebe con la ruta DEMO de Nubefact.
"""

from decimal import Decimal

import httpx
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.tiempo import ahora
from app.models import Comprobante, Empresa, Parametro, Sucursal, Usuario, Venta
from app.services import igv as igv_svc
from app.services.calculo import redondear
from app.services.correlativos import siguiente_numero
from app.services import parametros

CERO = Decimal("0")
TIPO_DOC_NUBEFACT = {"RUC": "6", "DNI": "1", "CE": "4", "PASAPORTE": "7"}
TIPO_COMPROBANTE_NUBEFACT = {"FACTURA": 1, "BOLETA": 2}
VIGENTES = ("PENDIENTE", "ACEPTADO")


def _param(db: Session, clave: str, defecto: str) -> str:
    return parametros.valor(db, clave, defecto)


def activa(db: Session) -> bool:
    return _param(db, "facturacion_electronica_activa", "false") == "true"


def proveedor_configurado() -> bool:
    return bool(settings.NUBEFACT_RUTA and settings.NUBEFACT_TOKEN)


def comprobante_vigente(venta: Venta) -> Comprobante | None:
    return next((c for c in venta.comprobantes if c.estado in VIGENTES), None)


class Nubefact:
    def __init__(self, cliente_http: httpx.Client | None = None):
        self.http = cliente_http or httpx.Client(timeout=30)

    def _post(self, cuerpo: dict) -> dict:
        r = self.http.post(settings.NUBEFACT_RUTA, json=cuerpo, headers={
            "Authorization": f'Token token="{settings.NUBEFACT_TOKEN}"', "Content-Type": "application/json"})
        try:
            datos = r.json()
        except ValueError:
            datos = {"errors": f"Respuesta no válida del proveedor (HTTP {r.status_code})"}
        if r.status_code >= 400 and "errors" not in datos:
            datos["errors"] = f"HTTP {r.status_code}"
        return datos

    def emitir(self, cuerpo: dict) -> dict:
        return self._post({"operacion": "generar_comprobante", **cuerpo})

    def consultar(self, c: Comprobante) -> dict:
        return self._post({"operacion": "consultar_comprobante", "tipo_de_comprobante": TIPO_COMPROBANTE_NUBEFACT[c.tipo],
                           "serie": c.serie, "numero": c.numero})

    def anular(self, c: Comprobante, motivo: str) -> dict:
        return self._post({"operacion": "generar_anulacion", "tipo_de_comprobante": TIPO_COMPROBANTE_NUBEFACT[c.tipo],
                           "serie": c.serie, "numero": c.numero, "motivo": motivo[:100]})


# Nubefact, tipo_de_igv: 1 = Gravado - Operación Onerosa, 8 = Exonerado - Operación Onerosa
TIPO_IGV_NUBEFACT = {"GRAVADO": 1, "EXONERADO": 8}


def _items(venta: Venta, tasa_igv: Decimal) -> list[dict]:
    exonerada = venta.afectacion_igv == "EXONERADO"
    items = []
    for d in venta.detalles:
        total = d.precio
        valor = total if exonerada else redondear(total / (1 + tasa_igv / 100))
        igv = total - valor
        items.append({
            "unidad_de_medida": "NIU", "codigo": d.producto.codigo, "descripcion": d.descripcion[:250],
            "cantidad": 1, "valor_unitario": str(valor), "precio_unitario": str(total), "subtotal": str(valor),
            "tipo_de_igv": TIPO_IGV_NUBEFACT[venta.afectacion_igv], "igv": str(igv), "total": str(total),
        })
    return items


def preparar(db: Session, venta: Venta, tipo: str, usuario: Usuario) -> Comprobante:
    """Valida, numera y guarda el comprobante en estado PENDIENTE (aún no enviado)."""
    if not activa(db):
        raise HTTPException(409, "La facturación electrónica está desactivada en Configuración")
    if not proveedor_configurado():
        raise HTTPException(409, "Falta configurar NUBEFACT_RUTA y NUBEFACT_TOKEN en el servidor")
    if venta.estado != "COMPLETADA":
        raise HTTPException(409, "Solo se emiten comprobantes de ventas completadas")
    if comprobante_vigente(venta):
        raise HTTPException(409, "La venta ya tiene un comprobante")
    c = venta.cliente
    if tipo == "FACTURA" and (c is None or c.tipo_documento != "RUC"):
        raise HTTPException(400, "Para emitir factura el cliente debe tener RUC")
    tope = Decimal(_param(db, "facturacion_monto_boleta_sin_dni", "700"))
    if tipo == "BOLETA" and c is None and venta.total > tope:
        raise HTTPException(400, f"Las boletas de más de S/ {tope} requieren el documento del cliente")

    sucursal = db.get(Sucursal, venta.sucursal_id)
    if tipo == "FACTURA":
        serie = sucursal.serie_factura or _param(db, "facturacion_serie_factura", "F001")
    else:
        serie = sucursal.serie_boleta or _param(db, "facturacion_serie_boleta", "B001")
    tasa = Decimal(_param(db, "igv_porcentaje", "18"))
    items = _items(venta, tasa)
    base = sum((Decimal(i["subtotal"]) for i in items), CERO)
    exonerada = venta.afectacion_igv == "EXONERADO"
    comp = Comprobante(
        tipo=tipo, serie=serie, numero=siguiente_numero(db, venta.sucursal_id, f"CPE_{serie}"), venta_id=venta.id,
        sucursal_id=venta.sucursal_id, usuario_id=usuario.id, fecha_emision=ahora().date(),
        cliente_tipo_documento=c.tipo_documento if c else "-",
        cliente_numero_documento=c.numero_documento if c else "-",
        cliente_nombre=c.nombre_completo if c else "CLIENTES VARIOS",
        cliente_direccion=", ".join(x for x in [c.direccion, c.distrito] if x) if c else None,
        gravada=CERO if exonerada else base, exonerada=base if exonerada else CERO,
        igv=sum((Decimal(i["igv"]) for i in items), CERO),
        total=sum((Decimal(i["total"]) for i in items), CERO), proveedor=_param(db, "facturacion_proveedor", "NUBEFACT"),
    )
    db.add(comp)
    db.flush()
    return comp


def cuerpo_nubefact(db: Session, comp: Comprobante, venta: Venta) -> dict:
    empresa = db.get(Empresa, 1)
    tasa = Decimal(_param(db, "igv_porcentaje", "18"))
    return {
        "tipo_de_comprobante": TIPO_COMPROBANTE_NUBEFACT[comp.tipo],
        "serie": comp.serie,
        "numero": comp.numero,
        "sunat_transaction": 1,
        "cliente_tipo_de_documento": TIPO_DOC_NUBEFACT.get(comp.cliente_tipo_documento, "-"),
        "cliente_numero_de_documento": comp.cliente_numero_documento,
        "cliente_denominacion": comp.cliente_nombre,
        "cliente_direccion": comp.cliente_direccion or "",
        "cliente_email": (venta.cliente.email if venta.cliente else None) or "",
        "fecha_de_emision": comp.fecha_emision.strftime("%d-%m-%Y"),
        "moneda": 1,
        "porcentaje_de_igv": str(tasa),
        "total_gravada": str(comp.gravada) if comp.gravada else "",
        "total_exonerada": str(comp.exonerada) if comp.exonerada else "",
        "total_igv": str(comp.igv),
        "total": str(comp.total),
        "enviar_automaticamente_a_la_sunat": True,
        "enviar_automaticamente_al_cliente": bool(venta.cliente and venta.cliente.email),
        "observaciones": (f"Venta {venta.codigo} - {empresa.nombre_comercial}"
                          + (f". {igv_svc.leyenda(db, venta.sucursal_id)}" if venta.afectacion_igv == "EXONERADO" else "")),
        "items": _items(venta, tasa),
    }


def aplicar_respuesta(comp: Comprobante, datos: dict) -> None:
    comp.intentos += 1
    comp.respuesta = datos
    errores = datos.get("errors")
    if errores:
        comp.estado = "ERROR"
        comp.descripcion_sunat = str(errores)[:500]
        return
    comp.enlace_pdf = datos.get("enlace_del_pdf") or comp.enlace_pdf
    comp.enlace_xml = datos.get("enlace_del_xml") or comp.enlace_xml
    comp.codigo_hash = datos.get("codigo_hash") or comp.codigo_hash
    comp.cadena_qr = datos.get("cadena_para_codigo_qr") or comp.cadena_qr
    comp.descripcion_sunat = (datos.get("sunat_description") or "")[:500] or comp.descripcion_sunat
    if datos.get("aceptada_por_sunat"):
        comp.estado = "ACEPTADO"
    elif datos.get("sunat_responsecode") not in (None, "", "0"):
        comp.estado = "RECHAZADO"
    else:
        comp.estado = "PENDIENTE"  # las boletas se informan en el resumen diario: se confirma después
