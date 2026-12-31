"""Servicio web SOAP de SUNAT para el emisor electrónico (SEE - Del Contribuyente).

- sendBill: factura, boleta o nota de crédito; responde al momento con el CDR (constancia de recepción).
- sendSummary: comunicación de baja o resumen diario; responde con un ticket.
- getStatus: estado del ticket (0 = procesado, 98 = en proceso, 99 = procesado con errores) y su CDR.
- getStatusCdr: CDR de un comprobante ya enviado (solo producción).

En el entorno beta SUNAT acepta el usuario «<RUC>MODDATOS» con clave «moddatos» y cualquier certificado.
"""

import base64
import io
import re
import time
import zipfile
from dataclasses import dataclass

import httpx
from lxml import etree

URLS = {
    "BETA": "https://e-beta.sunat.gob.pe/ol-ti-itcpfegem-beta/billService",
    "PRODUCCION": "https://e-factura.sunat.gob.pe/ol-ti-itcpfegem/billService",
}
URL_CONSULTA_CDR = "https://e-factura.sunat.gob.pe/ol-it-wsconscpegem/billConsultService"
USUARIO_BETA, CLAVE_BETA = "MODDATOS", "moddatos"
REINTENTOS_401 = 2

SOAP = "http://schemas.xmlsoap.org/soap/envelope/"
WSSE = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"
CDR_NS = {
    "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
    "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
}


class ErrorSunat(Exception):
    """SUNAT no recibió el documento (excepción 0100-1999, falla de red o respuesta inválida)."""

    def __init__(self, codigo: str, mensaje: str):
        super().__init__(f"{codigo}: {mensaje}" if codigo else mensaje)
        self.codigo = codigo
        self.mensaje = mensaje


@dataclass
class Cdr:
    codigo: str  # 0 = aceptado; 2000-3999 = rechazado; 4000+ = aceptado con observaciones
    descripcion: str
    observaciones: list[str]
    zip: bytes

    @property
    def aceptado(self) -> bool:
        return self.codigo == "0" or (self.codigo.isdigit() and int(self.codigo) >= 4000)


def comprimir(nombre: str, xml: bytes) -> bytes:
    salida = io.BytesIO()
    with zipfile.ZipFile(salida, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{nombre}.xml", xml)
    return salida.getvalue()


def leer_cdr(contenido_zip: bytes) -> Cdr:
    with zipfile.ZipFile(io.BytesIO(contenido_zip)) as z:
        nombre = next((n for n in z.namelist() if n.lower().endswith(".xml")), None)
        if nombre is None:
            raise ErrorSunat("", "La constancia de recepción (CDR) llegó vacía")
        raiz = etree.fromstring(z.read(nombre))
    respuesta = raiz.find(".//cac:DocumentResponse/cac:Response", CDR_NS)
    codigo = respuesta.findtext("cbc:ResponseCode", "", CDR_NS).strip() if respuesta is not None else ""
    descripcion = respuesta.findtext("cbc:Description", "", CDR_NS).strip() if respuesta is not None else ""
    notas = [n.text.strip() for n in raiz.findall("cbc:Note", CDR_NS) if n.text]
    return Cdr(codigo or "0", descripcion, notas, contenido_zip)


def _sobre(usuario: str, clave: str, operacion: str, campos: dict[str, str]) -> bytes:
    cuerpo = "".join(f"<{k}>{v}</{k}>" for k, v in campos.items())
    return (f'<soapenv:Envelope xmlns:soapenv="{SOAP}" xmlns:ser="http://service.sunat.gob.pe" xmlns:wsse="{WSSE}">'
            f"<soapenv:Header><wsse:Security><wsse:UsernameToken><wsse:Username>{_esc(usuario)}</wsse:Username>"
            f"<wsse:Password>{_esc(clave)}</wsse:Password></wsse:UsernameToken></wsse:Security></soapenv:Header>"
            f"<soapenv:Body><ser:{operacion}>{cuerpo}</ser:{operacion}></soapenv:Body></soapenv:Envelope>").encode()


def _esc(texto: str) -> str:
    return texto.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _texto(raiz, nombre: str) -> str | None:
    el = raiz.find(f".//{{*}}{nombre}")
    if el is None:
        el = raiz.find(f".//{nombre}")
    return el.text if el is not None and el.text is not None else None


class ClienteSunat:
    def __init__(self, modo: str, ruc: str, usuario_sol: str | None, clave_sol: str | None,
                 http: httpx.Client | None = None):
        self.modo = modo
        self.ruc = ruc
        if modo == "BETA":
            usuario_sol, clave_sol = USUARIO_BETA, CLAVE_BETA
        self.usuario = f"{ruc}{usuario_sol}"
        self.clave = clave_sol or ""
        self.http = http or httpx.Client(timeout=httpx.Timeout(60, connect=15))

    def _llamar(self, operacion: str, campos: dict[str, str], url: str | None = None):
        sobre = _sobre(self.usuario, self.clave, operacion, campos)
        for intento in range(REINTENTOS_401 + 1):
            try:
                r = self.http.post(url or URLS[self.modo], content=sobre, headers={
                    "Content-Type": "text/xml; charset=utf-8", "SOAPAction": f"urn:{operacion}"})
            except httpx.HTTPError as exc:
                raise ErrorSunat("", f"No se pudo conectar con SUNAT: {exc}") from None
            if r.status_code != 401 or intento == REINTENTOS_401:
                break
            time.sleep(2 * (intento + 1))  # el servidor de SUNAT a veces rechaza peticiones seguidas con 401
        if r.status_code == 401:
            raise ErrorSunat("401", "SUNAT no aceptó el usuario o la clave SOL (HTTP 401). Revise las credenciales; "
                                    "en el entorno beta suele ser momentáneo: reintente en unos minutos")
        try:
            raiz = etree.fromstring(r.content)
        except etree.XMLSyntaxError:
            raise ErrorSunat(str(r.status_code), f"Respuesta no válida de SUNAT (HTTP {r.status_code})") from None
        falla = raiz.find(f".//{{{SOAP}}}Fault")
        if falla is not None:
            codigo = falla.findtext("faultcode") or ""
            mensaje = falla.findtext("faultstring") or ""
            detalle = _texto(falla, "message")
            numero = re.search(r"(\d{4})", f"{codigo} {mensaje}")
            raise ErrorSunat(numero.group(1) if numero else codigo, detalle or mensaje or "Error de SUNAT")
        return raiz

    def enviar_comprobante(self, nombre: str, xml: bytes) -> Cdr:
        raiz = self._llamar("sendBill", {"fileName": f"{nombre}.zip",
                                         "contentFile": base64.b64encode(comprimir(nombre, xml)).decode()})
        contenido = _texto(raiz, "applicationResponse")
        if not contenido:
            raise ErrorSunat("", "SUNAT no devolvió la constancia de recepción")
        return leer_cdr(base64.b64decode(contenido))

    def enviar_resumen(self, nombre: str, xml: bytes) -> str:
        raiz = self._llamar("sendSummary", {"fileName": f"{nombre}.zip",
                                            "contentFile": base64.b64encode(comprimir(nombre, xml)).decode()})
        ticket = _texto(raiz, "ticket")
        if not ticket:
            raise ErrorSunat("", "SUNAT no devolvió el número de ticket")
        return ticket.strip()

    def estado_ticket(self, ticket: str) -> tuple[str, Cdr | None]:
        raiz = self._llamar("getStatus", {"ticket": ticket})
        codigo = (_texto(raiz, "statusCode") or "").strip()
        contenido = _texto(raiz, "content")
        cdr = leer_cdr(base64.b64decode(contenido)) if contenido and codigo in ("0", "99") else None
        return codigo, cdr

    def consultar_cdr(self, tipo: str, serie: str, numero: int) -> Cdr | None:
        if self.modo != "PRODUCCION":
            raise ErrorSunat("", "La consulta de CDR solo está disponible en producción")
        raiz = self._llamar("getStatusCdr", {"rucComprobante": self.ruc, "tipoComprobante": tipo,
                                             "serieComprobante": serie, "numeroComprobante": str(numero)},
                            URL_CONSULTA_CDR)
        contenido = _texto(raiz, "content")
        return leer_cdr(base64.b64decode(contenido)) if contenido else None
