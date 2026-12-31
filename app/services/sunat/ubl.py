"""XML de los comprobantes según los formatos de SUNAT.

- Factura (01) y boleta (03): UBL 2.1 `Invoice`.
- Nota de crédito (07): UBL 2.1 `CreditNote`.
- Comunicación de baja (RA): `VoidedDocuments` (facturas y sus notas).
- Resumen diario (RC): `SummaryDocuments`, usado aquí para anular boletas y sus notas (estado 3).

Cada XML lleva un `ext:ExtensionContent` vacío donde `firma.firmar` coloca la firma digital.
"""

from dataclasses import dataclass, field
from datetime import date, time
from decimal import Decimal

from lxml import etree

NS = {
    "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
    "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
    "ext": "urn:oasis:names:specification:ubl:schema:xsd:CommonExtensionComponents-2",
    "ds": "http://www.w3.org/2000/09/xmldsig#",
    "sac": "urn:sunat:names:specification:ubl:peru:schema:xsd:SunatAggregateComponents-1",
}
RAIZ = {
    "01": "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2",
    "03": "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2",
    "07": "urn:oasis:names:specification:ubl:schema:xsd:CreditNote-2",
    "RA": "urn:sunat:names:specification:ubl:peru:schema:xsd:VoidedDocuments-1",
    "RC": "urn:sunat:names:specification:ubl:peru:schema:xsd:SummaryDocuments-1",
}
MONEDA = "PEN"
FIRMA_ID = "SignatureSP"
# Catálogo 05 (tributos) y 07 (afectación del IGV)
TRIBUTO = {"GRAVADO": ("1000", "IGV", "VAT"), "EXONERADO": ("9997", "EXO", "VAT")}
AFECTACION = {"GRAVADO": "10", "EXONERADO": "20"}


@dataclass
class Emisor:
    ruc: str
    razon_social: str
    nombre_comercial: str | None
    direccion: str | None
    codigo_establecimiento: str = "0000"


@dataclass
class Linea:
    codigo: str
    descripcion: str
    valor: Decimal  # sin IGV
    igv: Decimal
    total: Decimal  # precio de venta, con IGV
    cantidad: int = 1


@dataclass
class Documento:
    tipo: str  # 01 factura | 03 boleta | 07 nota de crédito
    serie: str
    numero: int
    fecha: date
    hora: time
    cliente_tipo: str  # catálogo 06
    cliente_documento: str
    cliente_nombre: str
    cliente_direccion: str | None
    afectacion: str  # GRAVADO | EXONERADO
    tasa_igv: Decimal
    base: Decimal  # operación gravada o exonerada
    igv: Decimal
    total: Decimal
    lineas: list[Linea]
    leyendas: list[tuple[str, str]] = field(default_factory=list)  # catálogo 52: (código, texto)
    # Solo para notas de crédito
    referencia_tipo: str | None = None
    referencia_numero: str | None = None  # p. ej. F001-123
    motivo_codigo: str | None = None  # catálogo 09
    motivo: str | None = None

    @property
    def id(self) -> str:
        return f"{self.serie}-{self.numero}"


@dataclass
class LineaResumen:
    tipo: str  # 01 | 03 | 07
    serie: str
    numero: int
    motivo: str = ""
    # Solo para el resumen diario (boletas)
    cliente_tipo: str = "-"
    cliente_documento: str = "-"
    afectacion: str = "GRAVADO"
    base: Decimal = Decimal("0")
    igv: Decimal = Decimal("0")
    total: Decimal = Decimal("0")
    tasa_igv: Decimal = Decimal("18")
    referencia_tipo: str | None = None
    referencia_numero: str | None = None


def _q(tag: str) -> str:
    prefijo, nombre = tag.split(":")
    return f"{{{NS[prefijo]}}}{nombre}"


def _e(padre, tag: str, texto=None, **atributos):
    el = etree.SubElement(padre, _q(tag), {k.replace("_", ""): v for k, v in atributos.items()} if atributos else None)
    if texto is not None:
        el.text = texto if isinstance(texto, str) else str(texto)
    return el


def _m(v: Decimal) -> str:
    return f"{Decimal(v):.2f}"


def _raiz(tipo: str):
    nombres = {"01": "Invoice", "03": "Invoice", "07": "CreditNote", "RA": "VoidedDocuments", "RC": "SummaryDocuments"}
    nsmap = {None: RAIZ[tipo], **{k: v for k, v in NS.items() if k != "sac" or tipo in ("RA", "RC")}}
    raiz = etree.Element(f"{{{RAIZ[tipo]}}}{nombres[tipo]}", nsmap=nsmap)
    _e(_e(_e(raiz, "ext:UBLExtensions"), "ext:UBLExtension"), "ext:ExtensionContent")
    return raiz


def _firma(raiz, documento_id: str, emisor: Emisor) -> None:
    s = _e(raiz, "cac:Signature")
    _e(s, "cbc:ID", documento_id)
    parte = _e(s, "cac:SignatoryParty")
    _e(_e(parte, "cac:PartyIdentification"), "cbc:ID", emisor.ruc)
    _e(_e(parte, "cac:PartyName"), "cbc:Name", emisor.razon_social)
    _e(_e(_e(s, "cac:DigitalSignatureAttachment"), "cac:ExternalReference"), "cbc:URI", f"#{FIRMA_ID}")


def _emisor(raiz, emisor: Emisor) -> None:
    parte = _e(_e(raiz, "cac:AccountingSupplierParty"), "cac:Party")
    _e(_e(parte, "cac:PartyIdentification"), "cbc:ID", emisor.ruc, schemeID="6")
    if emisor.nombre_comercial:
        _e(_e(parte, "cac:PartyName"), "cbc:Name", emisor.nombre_comercial)
    legal = _e(parte, "cac:PartyLegalEntity")
    _e(legal, "cbc:RegistrationName", emisor.razon_social)
    domicilio = _e(legal, "cac:RegistrationAddress")
    _e(domicilio, "cbc:AddressTypeCode", emisor.codigo_establecimiento)
    if emisor.direccion:
        _e(_e(domicilio, "cac:AddressLine"), "cbc:Line", emisor.direccion)


def _cliente(raiz, d: Documento) -> None:
    parte = _e(_e(raiz, "cac:AccountingCustomerParty"), "cac:Party")
    _e(_e(parte, "cac:PartyIdentification"), "cbc:ID", d.cliente_documento, schemeID=d.cliente_tipo)
    legal = _e(parte, "cac:PartyLegalEntity")
    _e(legal, "cbc:RegistrationName", d.cliente_nombre)
    if d.cliente_direccion:
        _e(_e(_e(legal, "cac:RegistrationAddress"), "cac:AddressLine"), "cbc:Line", d.cliente_direccion)


def _impuesto(padre, afectacion: str, base: Decimal, igv: Decimal, tasa: Decimal | None = None) -> None:
    total = _e(padre, "cac:TaxTotal")
    _e(total, "cbc:TaxAmount", _m(igv), currencyID=MONEDA)
    sub = _e(total, "cac:TaxSubtotal")
    _e(sub, "cbc:TaxableAmount", _m(base), currencyID=MONEDA)
    _e(sub, "cbc:TaxAmount", _m(igv), currencyID=MONEDA)
    categoria = _e(sub, "cac:TaxCategory")
    if tasa is not None:  # nivel de línea
        _e(categoria, "cbc:Percent", f"{Decimal(tasa):.2f}" if afectacion == "GRAVADO" else "0.00")
        _e(categoria, "cbc:TaxExemptionReasonCode", AFECTACION[afectacion])
    codigo, nombre, tipo = TRIBUTO[afectacion]
    esquema = _e(categoria, "cac:TaxScheme")
    _e(esquema, "cbc:ID", codigo)
    _e(esquema, "cbc:Name", nombre)
    _e(esquema, "cbc:TaxTypeCode", tipo)


def comprobante(emisor: Emisor, d: Documento) -> etree._Element:
    """Factura, boleta o nota de crédito, sin firmar."""
    nota = d.tipo == "07"
    raiz = _raiz(d.tipo)
    _e(raiz, "cbc:UBLVersionID", "2.1")
    _e(raiz, "cbc:CustomizationID", "2.0")
    _e(raiz, "cbc:ID", d.id)
    _e(raiz, "cbc:IssueDate", d.fecha.isoformat())
    _e(raiz, "cbc:IssueTime", d.hora.strftime("%H:%M:%S"))
    if not nota:
        _e(raiz, "cbc:InvoiceTypeCode", d.tipo, listID="0101")  # 0101 = venta interna
    for codigo, texto in d.leyendas:
        _e(raiz, "cbc:Note", texto, languageLocaleID=codigo)
    _e(raiz, "cbc:DocumentCurrencyCode", MONEDA)
    if nota:
        discrepancia = _e(raiz, "cac:DiscrepancyResponse")
        _e(discrepancia, "cbc:ReferenceID", d.referencia_numero)
        _e(discrepancia, "cbc:ResponseCode", d.motivo_codigo)
        _e(discrepancia, "cbc:Description", (d.motivo or "")[:250])
        ref = _e(_e(raiz, "cac:BillingReference"), "cac:InvoiceDocumentReference")
        _e(ref, "cbc:ID", d.referencia_numero)
        _e(ref, "cbc:DocumentTypeCode", d.referencia_tipo)
    _firma(raiz, d.id, emisor)
    _emisor(raiz, emisor)
    _cliente(raiz, d)
    if d.tipo == "01":  # forma de pago, obligatoria en facturas
        pago = _e(raiz, "cac:PaymentTerms")
        _e(pago, "cbc:ID", "FormaPago")
        _e(pago, "cbc:PaymentMeansID", "Contado")
    _impuesto(raiz, d.afectacion, d.base, d.igv)
    totales = _e(raiz, "cac:LegalMonetaryTotal")
    _e(totales, "cbc:LineExtensionAmount", _m(d.base), currencyID=MONEDA)
    _e(totales, "cbc:TaxInclusiveAmount", _m(d.total), currencyID=MONEDA)
    _e(totales, "cbc:PayableAmount", _m(d.total), currencyID=MONEDA)
    for i, ln in enumerate(d.lineas, 1):
        linea = _e(raiz, "cac:CreditNoteLine" if nota else "cac:InvoiceLine")
        _e(linea, "cbc:ID", i)
        _e(linea, "cbc:CreditedQuantity" if nota else "cbc:InvoicedQuantity", ln.cantidad, unitCode="NIU")
        _e(linea, "cbc:LineExtensionAmount", _m(ln.valor), currencyID=MONEDA)
        precio = _e(_e(linea, "cac:PricingReference"), "cac:AlternativeConditionPrice")
        _e(precio, "cbc:PriceAmount", _m(ln.total / ln.cantidad), currencyID=MONEDA)
        _e(precio, "cbc:PriceTypeCode", "01")  # precio unitario con IGV
        _impuesto(linea, d.afectacion, ln.valor, ln.igv, d.tasa_igv)
        item = _e(linea, "cac:Item")
        _e(item, "cbc:Description", ln.descripcion[:500])
        _e(_e(item, "cac:SellersItemIdentification"), "cbc:ID", ln.codigo[:30])
        _e(_e(linea, "cac:Price"), "cbc:PriceAmount", _m(ln.valor / ln.cantidad), currencyID=MONEDA)
    return raiz


def _cabecera_resumen(raiz, tipo: str, documento_id: str, fecha_referencia: date, fecha: date, emisor: Emisor):
    _e(raiz, "cbc:UBLVersionID", "2.0")
    _e(raiz, "cbc:CustomizationID", "1.0" if tipo == "RA" else "1.1")
    _e(raiz, "cbc:ID", documento_id)
    _e(raiz, "cbc:ReferenceDate", fecha_referencia.isoformat())
    _e(raiz, "cbc:IssueDate", fecha.isoformat())
    _firma(raiz, documento_id, emisor)
    proveedor = _e(raiz, "cac:AccountingSupplierParty")
    _e(proveedor, "cbc:CustomerAssignedAccountID", emisor.ruc)
    _e(proveedor, "cbc:AdditionalAccountID", "6")
    _e(_e(_e(proveedor, "cac:Party"), "cac:PartyLegalEntity"), "cbc:RegistrationName", emisor.razon_social)


def baja(emisor: Emisor, documento_id: str, fecha_referencia: date, fecha: date,
         lineas: list[LineaResumen]) -> etree._Element:
    """Comunicación de baja (RA-AAAAMMDD-n) de facturas y sus notas."""
    raiz = _raiz("RA")
    _cabecera_resumen(raiz, "RA", documento_id, fecha_referencia, fecha, emisor)
    for i, ln in enumerate(lineas, 1):
        linea = _e(raiz, "sac:VoidedDocumentsLine")
        _e(linea, "cbc:LineID", i)
        _e(linea, "cbc:DocumentTypeCode", ln.tipo)
        _e(linea, "sac:DocumentSerialID", ln.serie)
        _e(linea, "sac:DocumentNumberID", ln.numero)
        _e(linea, "sac:VoidReasonDescription", ln.motivo[:100])
    return raiz


def resumen_anulacion(emisor: Emisor, documento_id: str, fecha_referencia: date, fecha: date,
                      lineas: list[LineaResumen]) -> etree._Element:
    """Resumen diario (RC-AAAAMMDD-n) que da de baja boletas ya informadas (estado 3 = anulado)."""
    raiz = _raiz("RC")
    _cabecera_resumen(raiz, "RC", documento_id, fecha_referencia, fecha, emisor)
    for i, ln in enumerate(lineas, 1):
        linea = _e(raiz, "sac:SummaryDocumentsLine")
        _e(linea, "cbc:LineID", i)
        _e(linea, "cbc:DocumentTypeCode", ln.tipo)
        _e(linea, "cbc:ID", f"{ln.serie}-{ln.numero}")
        cliente = _e(linea, "cac:AccountingCustomerParty")
        _e(cliente, "cbc:CustomerAssignedAccountID", ln.cliente_documento)
        _e(cliente, "cbc:AdditionalAccountID", ln.cliente_tipo)
        if ln.referencia_numero:
            ref = _e(_e(linea, "cac:BillingReference"), "cac:InvoiceDocumentReference")
            _e(ref, "cbc:ID", ln.referencia_numero)
            _e(ref, "cbc:DocumentTypeCode", ln.referencia_tipo)
        _e(_e(linea, "cac:Status"), "cbc:ConditionCode", "3")
        _e(linea, "sac:TotalAmount", _m(ln.total), currencyID=MONEDA)
        pago = _e(linea, "sac:BillingPayment")
        _e(pago, "cbc:PaidAmount", _m(ln.base), currencyID=MONEDA)
        _e(pago, "cbc:InstructionID", "01" if ln.afectacion == "GRAVADO" else "02")
        total = _e(linea, "cac:TaxTotal")
        _e(total, "cbc:TaxAmount", _m(ln.igv), currencyID=MONEDA)
        sub = _e(total, "cac:TaxSubtotal")
        _e(sub, "cbc:TaxAmount", _m(ln.igv), currencyID=MONEDA)
        categoria = _e(sub, "cac:TaxCategory")
        _e(categoria, "cbc:Percent", f"{Decimal(ln.tasa_igv):.2f}")
        esquema = _e(categoria, "cac:TaxScheme")
        _e(esquema, "cbc:ID", "1000")
        _e(esquema, "cbc:Name", "IGV")
        _e(esquema, "cbc:TaxTypeCode", "VAT")
    return raiz
