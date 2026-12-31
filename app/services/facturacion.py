"""Comprobantes electrónicos emitidos directamente a SUNAT (SEE - Del Contribuyente), sin OSE ni proveedores.

Flujo:
- Boleta, factura y nota de crédito: se arma el XML UBL 2.1, se firma con el certificado digital de la empresa y se
  envía con sendBill. SUNAT responde al momento con el CDR: ACEPTADO o RECHAZADO. Si no llega a SUNAT (red caída,
  excepción 0100-1999) queda en ERROR y se reintenta con el mismo número y el mismo XML.
- Anulación de un comprobante aceptado (hasta 7 días después de emitido): facturas y sus notas por comunicación de
  baja (RA), boletas y sus notas por resumen diario (RC). SUNAT responde con un ticket: queda ANULANDO hasta que se
  consulta el ticket (botón «Consultar» o el proceso de tareas).
- Pasado ese plazo, o para revertir una venta, se emite una nota de crédito por el total, que deja anulado el
  comprobante original cuando SUNAT la acepta.

El certificado y la clave SOL se configuran en Configuración → Impuestos y SUNAT (ver api/configuracion.py).
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.tiempo import ahora
from app.models import Comprobante, ConfiguracionSunat, Empresa, Sucursal, Usuario, Venta
from app.models.notificacion import ESTADOS_VIGENTES
from app.services import igv as igv_svc
from app.services import parametros
from app.services.calculo import redondear
from app.services.correlativos import siguiente_numero
from app.services.sunat import certificado as cert_svc
from app.services.sunat import firma, ubl
from app.services.sunat.cifrado import descifrar
from app.services.sunat.cliente import Cdr, ClienteSunat, ErrorSunat
from app.services.sunat.letras import importe_en_letras

CERO = Decimal("0")
TIPO_SUNAT = {"FACTURA": "01", "BOLETA": "03", "NOTA_CREDITO": "07"}
NOMBRE_TIPO = {"FACTURA": "Factura electrónica", "BOLETA": "Boleta de venta electrónica",
               "NOTA_CREDITO": "Nota de crédito electrónica"}
DOC_CLIENTE = {"RUC": "6", "DNI": "1", "CE": "4", "PASAPORTE": "7", "-": "-"}  # catálogo 06
# Catálogo 09: motivos de nota de crédito que se usan aquí (siempre por el total del comprobante)
MOTIVOS_NOTA = {"01": "Anulación de la operación", "02": "Anulación por error en el RUC", "06": "Devolución total"}
DIAS_PARA_BAJA = 7
# Excepciones de sendBill que indican que SUNAT ya tiene el comprobante: se confirma consultando el CDR
YA_REGISTRADO = {"1032", "1033"}

Proveedor = Callable[[Session], ClienteSunat]


def _param(db: Session, clave: str, defecto: str) -> str:
    return parametros.valor(db, clave, defecto)


def activa(db: Session) -> bool:
    return _param(db, "facturacion_electronica_activa", "false") == "true"


def comprobante_vigente(venta: Venta) -> Comprobante | None:
    return next((c for c in venta.comprobantes if c.tipo != "NOTA_CREDITO" and c.estado in ESTADOS_VIGENTES), None)


# ------------------------------------------------------------------ credenciales
def configuracion(db: Session) -> ConfiguracionSunat:
    cfg = db.get(ConfiguracionSunat, 1)
    if cfg is None:
        cfg = ConfiguracionSunat(id=1, modo="BETA")
        db.add(cfg)
        db.flush()
    return cfg


def faltantes(db: Session) -> list[str]:
    """Lo que falta configurar para poder emitir (vacío = listo)."""
    cfg = configuracion(db)
    empresa = db.get(Empresa, 1)
    falta = []
    if not (empresa and empresa.ruc and len(empresa.ruc) == 11 and empresa.ruc.isdigit()):
        falta.append("El RUC de la empresa (11 dígitos) en Datos de la empresa")
    if not cfg.certificado:
        falta.append("El certificado digital (.pfx)")
    elif cfg.certificado_vence and cfg.certificado_vence < ahora():
        falta.append("Un certificado digital vigente: el actual venció")
    if cfg.modo == "PRODUCCION":
        if cfg.certificado_prueba:
            falta.append("El certificado digital real: el de prueba solo sirve en el entorno beta")
        if not (cfg.usuario_sol and cfg.clave_sol):
            falta.append("El usuario y la clave SOL secundarios")
    return falta


def cargar_certificado(cfg: ConfiguracionSunat) -> cert_svc.Certificado:
    try:
        return cert_svc.cargar(descifrar(cfg.certificado), descifrar(cfg.clave_certificado).decode())
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None


def cliente(db: Session) -> ClienteSunat:
    """Cliente del servicio web de SUNAT con las credenciales guardadas."""
    cfg = configuracion(db)
    empresa = db.get(Empresa, 1)
    clave = None
    if cfg.modo == "PRODUCCION" and cfg.clave_sol:
        try:
            clave = descifrar(cfg.clave_sol).decode()
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
    return ClienteSunat(cfg.modo, empresa.ruc, cfg.usuario_sol, clave)


def _emisor(db: Session, sucursal_id: int) -> ubl.Emisor:
    empresa = db.get(Empresa, 1)
    sucursal = db.get(Sucursal, sucursal_id)
    return ubl.Emisor(empresa.ruc, empresa.razon_social, empresa.nombre_comercial, empresa.direccion,
                      (sucursal.codigo_sunat if sucursal else None) or "0000")


def _exigir_listo(db: Session) -> None:
    if not activa(db):
        raise HTTPException(409, "La facturación electrónica está desactivada en Configuración")
    falta = faltantes(db)
    if falta:
        raise HTTPException(409, "Falta configurar en Configuración → Impuestos y SUNAT: " + "; ".join(falta))


# ------------------------------------------------------------------ preparación
@dataclass
class _Linea:
    codigo: str
    descripcion: str
    valor: Decimal
    igv: Decimal
    total: Decimal


def _lineas(venta: Venta, tasa_igv: Decimal) -> list[_Linea]:
    exonerada = venta.afectacion_igv == "EXONERADO"
    lineas = []
    for d in venta.detalles:
        total = d.precio
        valor = total if exonerada else redondear(total / (1 + tasa_igv / 100))
        lineas.append(_Linea(d.producto.codigo, d.descripcion[:250], valor, total - valor, total))
    return lineas


def preparar(db: Session, venta: Venta, tipo: str, usuario: Usuario) -> Comprobante:
    """Valida, numera y guarda la boleta o factura en estado ERROR hasta que se envía (aún no llegó a SUNAT)."""
    _exigir_listo(db)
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
    lineas = _lineas(venta, Decimal(_param(db, "igv_porcentaje", "18")))
    base = sum((ln.valor for ln in lineas), CERO)
    exonerada = venta.afectacion_igv == "EXONERADO"
    comp = Comprobante(
        tipo=tipo, serie=serie, numero=siguiente_numero(db, venta.sucursal_id, f"CPE_{serie}"), venta_id=venta.id,
        sucursal_id=venta.sucursal_id, usuario_id=usuario.id, fecha_emision=ahora().date(), estado="ERROR",
        cliente_tipo_documento=c.tipo_documento if c else "-",
        cliente_numero_documento=c.numero_documento if c else "-",
        cliente_nombre=c.nombre_completo if c else "CLIENTES VARIOS",
        cliente_direccion=", ".join(x for x in [c.direccion, c.distrito] if x) if c else None,
        gravada=CERO if exonerada else base, exonerada=base if exonerada else CERO,
        igv=sum((ln.igv for ln in lineas), CERO), total=sum((ln.total for ln in lineas), CERO), proveedor="SUNAT",
        descripcion_sunat="Aún no enviado a SUNAT",
    )
    db.add(comp)
    db.flush()
    return comp


def preparar_nota(db: Session, original: Comprobante, motivo_codigo: str, motivo: str,
                  usuario: Usuario) -> Comprobante:
    """Nota de crédito por el total de una boleta o factura aceptada."""
    _exigir_listo(db)
    if original.tipo == "NOTA_CREDITO":
        raise HTTPException(409, "No se emite una nota de crédito sobre otra nota de crédito")
    if original.estado != "ACEPTADO":
        raise HTTPException(409, "Solo se emiten notas de crédito de comprobantes aceptados por SUNAT")
    if motivo_codigo not in MOTIVOS_NOTA:
        raise HTTPException(400, "Motivo de nota de crédito no válido")
    if motivo_codigo == "02" and original.tipo != "FACTURA":
        raise HTTPException(400, "El motivo «error en el RUC» solo aplica a facturas")
    otra = db.scalar(select(Comprobante).where(Comprobante.comprobante_ref_id == original.id,
                                               Comprobante.estado.in_(("ERROR", *ESTADOS_VIGENTES))))
    if otra:
        raise HTTPException(409, f"Ya existe la nota de crédito {otra.numero_completo} para este comprobante")
    if original.tipo == "FACTURA":
        serie = _param(db, "facturacion_serie_nc_factura", "FC01")
    else:
        serie = _param(db, "facturacion_serie_nc_boleta", "BC01")
    nota = Comprobante(
        tipo="NOTA_CREDITO", serie=serie, numero=siguiente_numero(db, original.sucursal_id, f"CPE_{serie}"),
        venta_id=original.venta_id, sucursal_id=original.sucursal_id, usuario_id=usuario.id,
        fecha_emision=ahora().date(), estado="ERROR", cliente_tipo_documento=original.cliente_tipo_documento,
        cliente_numero_documento=original.cliente_numero_documento, cliente_nombre=original.cliente_nombre,
        cliente_direccion=original.cliente_direccion, gravada=original.gravada, exonerada=original.exonerada,
        igv=original.igv, total=original.total, proveedor="SUNAT", comprobante_ref_id=original.id,
        motivo_codigo=motivo_codigo, motivo_anulacion=None, descripcion_sunat="Aún no enviado a SUNAT",
        respuesta={"motivo": motivo},
    )
    nota.referencia = original
    db.add(nota)
    db.flush()
    return nota


# ------------------------------------------------------------------ XML
def nombre_archivo(db: Session, comp: Comprobante) -> str:
    return f"{db.get(Empresa, 1).ruc}-{TIPO_SUNAT[comp.tipo]}-{comp.serie}-{comp.numero}"


def documento(db: Session, comp: Comprobante) -> ubl.Documento:
    venta = db.get(Venta, comp.venta_id)
    tasa = Decimal(_param(db, "igv_porcentaje", "18"))
    lineas = [ubl.Linea(ln.codigo, ln.descripcion, ln.valor, ln.igv, ln.total) for ln in _lineas(venta, tasa)]
    exonerada = comp.exonerada > 0 or (comp.gravada == 0 and comp.igv == 0)
    leyendas = [("1000", importe_en_letras(comp.total))]
    if exonerada:
        leyendas.append(("2001", igv_svc.leyenda(db, comp.sucursal_id)[:200]))
    ref = comp.referencia
    return ubl.Documento(
        tipo=TIPO_SUNAT[comp.tipo], serie=comp.serie, numero=comp.numero, fecha=comp.fecha_emision,
        hora=(comp.creado_en or ahora()).time().replace(microsecond=0),
        cliente_tipo=DOC_CLIENTE.get(comp.cliente_tipo_documento, "-"),
        cliente_documento=comp.cliente_numero_documento, cliente_nombre=comp.cliente_nombre,
        cliente_direccion=comp.cliente_direccion, afectacion="EXONERADO" if exonerada else "GRAVADO",
        tasa_igv=tasa, base=comp.exonerada if exonerada else comp.gravada, igv=comp.igv, total=comp.total,
        lineas=lineas, leyendas=leyendas,
        referencia_tipo=TIPO_SUNAT[ref.tipo] if ref else None,
        referencia_numero=f"{ref.serie}-{ref.numero}" if ref else None,
        motivo_codigo=comp.motivo_codigo,
        motivo=((comp.respuesta or {}).get("motivo") or MOTIVOS_NOTA.get(comp.motivo_codigo or "", "")) if ref else None,
    )


def _firmar(db: Session, comp: Comprobante) -> bytes:
    """XML firmado del comprobante. Se arma una sola vez: los reintentos envían exactamente el mismo."""
    if comp.xml:
        return comp.xml
    cfg = configuracion(db)
    xml, resumen = firma.firmar(ubl.comprobante(_emisor(db, comp.sucursal_id), documento(db, comp)),
                                cargar_certificado(cfg))
    comp.xml = xml
    comp.codigo_hash = resumen
    comp.cadena_qr = "|".join([
        db.get(Empresa, 1).ruc, TIPO_SUNAT[comp.tipo], comp.serie, str(comp.numero), f"{comp.igv:.2f}",
        f"{comp.total:.2f}", comp.fecha_emision.isoformat(), DOC_CLIENTE.get(comp.cliente_tipo_documento, "-"),
        comp.cliente_numero_documento, resumen, ""])
    return xml


# ------------------------------------------------------------------ envío y respuesta
def _aplicar_cdr(comp: Comprobante, cdr: Cdr) -> None:
    comp.cdr = cdr.zip
    texto = cdr.descripcion or ("Aceptado" if cdr.aceptado else "Rechazado")
    if cdr.observaciones:
        texto += ". Observaciones: " + "; ".join(cdr.observaciones)
    comp.descripcion_sunat = texto[:500]
    comp.respuesta = {**(comp.respuesta or {}), "codigo": cdr.codigo, "observaciones": cdr.observaciones}
    comp.estado = "ACEPTADO" if cdr.aceptado else "RECHAZADO"
    if comp.tipo == "NOTA_CREDITO" and cdr.aceptado and comp.referencia:
        comp.referencia.estado = "ANULADO"
        comp.referencia.motivo_anulacion = f"Nota de crédito {comp.numero_completo}"


def enviar(db: Session, comp: Comprobante, proveedor: Proveedor) -> Comprobante:
    xml = _firmar(db, comp)
    db.flush()  # el XML y su resumen quedan guardados aunque el envío falle
    comp.intentos += 1
    try:
        cdr = proveedor(db).enviar_comprobante(nombre_archivo(db, comp), xml)
    except ErrorSunat as exc:
        if exc.codigo in YA_REGISTRADO:
            comp.estado = "PENDIENTE"
            comp.descripcion_sunat = f"SUNAT ya tiene registrado el comprobante ({exc}). Consulte su CDR."[:500]
        elif exc.codigo.isdigit() and 2000 <= int(exc.codigo) < 4000:
            comp.estado = "RECHAZADO"
            comp.descripcion_sunat = str(exc)[:500]
        else:
            comp.estado = "ERROR"
            comp.descripcion_sunat = str(exc)[:500]
        comp.respuesta = {**(comp.respuesta or {}), "codigo": exc.codigo}
        return comp
    _aplicar_cdr(comp, cdr)
    return comp


def consultar(db: Session, comp: Comprobante, proveedor: Proveedor) -> Comprobante:
    """Consulta en SUNAT el ticket de una baja en proceso o el CDR de un comprobante pendiente."""
    try:
        if comp.estado == "ANULANDO":
            codigo, cdr = proveedor(db).estado_ticket(comp.ticket)
            _aplicar_baja(comp, codigo, cdr)
        elif comp.estado == "PENDIENTE":
            cdr = proveedor(db).consultar_cdr(TIPO_SUNAT[comp.tipo], comp.serie, comp.numero)
            if cdr is None:
                raise HTTPException(409, "SUNAT aún no tiene la constancia de este comprobante")
            _aplicar_cdr(comp, cdr)
        else:
            raise HTTPException(409, "Este comprobante no tiene nada pendiente de consultar")
    except ErrorSunat as exc:
        raise HTTPException(502, f"SUNAT: {exc}") from None
    return comp


# ------------------------------------------------------------------ bajas
def _numero_resumen(db: Session, prefijo: str) -> str:
    hoy = ahora().date()
    # Numeración única por RUC y día: se guarda en la primera sucursal
    sucursal = db.scalar(select(func.min(Sucursal.id)))
    return f"{prefijo}-{hoy:%Y%m%d}-{siguiente_numero(db, sucursal, f'{prefijo}_{hoy:%Y%m%d}')}"


def anular(db: Session, comp: Comprobante, motivo: str, proveedor: Proveedor) -> Comprobante:
    if comp.estado == "ERROR":  # nunca llegó a SUNAT: se anula solo aquí
        comp.estado = "ANULADO"
        comp.motivo_anulacion = motivo
        return comp
    if comp.estado != "ACEPTADO":
        raise HTTPException(409, f"No se puede anular un comprobante {comp.estado.lower()}")
    if comp.tipo != "NOTA_CREDITO" and comp.motivo_anulacion and comp.motivo_anulacion.startswith("Nota de crédito"):
        raise HTTPException(409, "El comprobante ya fue anulado con una nota de crédito")
    hoy = ahora().date()
    if hoy - comp.fecha_emision > timedelta(days=DIAS_PARA_BAJA):
        raise HTTPException(409, f"Pasaron más de {DIAS_PARA_BAJA} días desde la emisión: SUNAT ya no acepta la baja. "
                                 "Emita una nota de crédito por el total.")
    de_boleta = comp.serie.startswith("B")
    ref = comp.referencia
    linea = ubl.LineaResumen(
        tipo=TIPO_SUNAT[comp.tipo], serie=comp.serie, numero=comp.numero, motivo=motivo,
        cliente_tipo=DOC_CLIENTE.get(comp.cliente_tipo_documento, "-"), cliente_documento=comp.cliente_numero_documento,
        afectacion="EXONERADO" if comp.exonerada > 0 else "GRAVADO", base=comp.exonerada or comp.gravada,
        igv=comp.igv, total=comp.total, tasa_igv=Decimal(_param(db, "igv_porcentaje", "18")),
        referencia_tipo=TIPO_SUNAT[ref.tipo] if ref else None,
        referencia_numero=f"{ref.serie}-{ref.numero}" if ref else None)
    prefijo = "RC" if de_boleta else "RA"
    resumen_id = _numero_resumen(db, prefijo)
    emisor = _emisor(db, comp.sucursal_id)
    raiz = (ubl.resumen_anulacion if de_boleta else ubl.baja)(emisor, resumen_id, comp.fecha_emision, hoy, [linea])
    xml, _ = firma.firmar(raiz, cargar_certificado(configuracion(db)))
    try:
        ticket = proveedor(db).enviar_resumen(f"{emisor.ruc}-{resumen_id}", xml)
    except ErrorSunat as exc:
        raise HTTPException(502, f"SUNAT no recibió la baja: {exc}") from None
    comp.estado = "ANULANDO"
    comp.resumen_id = resumen_id
    comp.ticket = ticket
    comp.motivo_anulacion = motivo
    comp.descripcion_sunat = f"Baja enviada ({resumen_id}, ticket {ticket}): esperando respuesta de SUNAT"
    return comp


def _aplicar_baja(comp: Comprobante, codigo: str, cdr: Cdr | None) -> None:
    if codigo == "98" or (codigo not in ("0", "99")):
        comp.descripcion_sunat = f"Baja {comp.resumen_id} en proceso en SUNAT (ticket {comp.ticket})"
        return
    if codigo == "0" and cdr is not None and cdr.aceptado:
        comp.estado = "ANULADO"
        comp.descripcion_sunat = (cdr.descripcion or "Baja aceptada")[:500]
        ref = comp.referencia
        if comp.tipo == "NOTA_CREDITO" and ref and ref.estado == "ANULADO" and \
                (ref.motivo_anulacion or "").startswith("Nota de crédito"):
            ref.estado = "ACEPTADO"  # al anular la nota, el comprobante original vuelve a valer
            ref.motivo_anulacion = None
        return
    comp.estado = "ACEPTADO"  # la baja fue rechazada: el comprobante sigue vigente
    comp.motivo_anulacion = None
    comp.descripcion_sunat = f"SUNAT rechazó la baja {comp.resumen_id}: {cdr.descripcion if cdr else codigo}"[:500]


def revisar_bajas_pendientes(db: Session, proveedor: Proveedor = cliente) -> int:
    """Consulta los tickets de las bajas en proceso (lo llama el proceso de tareas). Devuelve cuántas cambiaron."""
    cambios = 0
    for comp in db.scalars(select(Comprobante).where(Comprobante.estado == "ANULANDO")):
        try:
            consultar(db, comp, proveedor)
        except HTTPException:
            continue
        cambios += comp.estado != "ANULANDO"
    db.commit()
    return cambios
