"""Emisión directa a SUNAT con un servicio web simulado. La firma digital y el XML son los reales."""

import io
import zipfile
from datetime import timedelta
from decimal import Decimal

import pytest
from lxml import etree
from signxml import XMLVerifier

from app.api import comprobantes as api_comprobantes
from app.main import app
from app.models import Comprobante
from app.services.sunat import ubl
from app.services.sunat.cliente import Cdr, ErrorSunat
from tests.conftest import API
from tests.test_fase5 import CLIENTE

RUC = "20601234567"


class SunatFalso:
    def __init__(self):
        self.enviados: list[tuple[str, bytes]] = []
        self.resumenes: list[tuple[str, bytes]] = []
        self.respuesta = "0"
        self.estado = "0"
        self.falla: ErrorSunat | None = None

    def enviar_comprobante(self, nombre, xml):
        if self.falla:
            raise self.falla
        self.enviados.append((nombre, xml))
        texto = "ha sido aceptada" if self.respuesta == "0" else "El RUC del receptor no existe"
        return Cdr(self.respuesta, f"El comprobante {nombre} {texto}", [], b"PK-cdr")

    def enviar_resumen(self, nombre, xml):
        self.resumenes.append((nombre, xml))
        return "1798667699529"

    def estado_ticket(self, ticket):
        if self.estado == "98":
            return "98", None
        return self.estado, Cdr("0" if self.estado == "0" else "2105", "Resumen procesado", [], b"PK-cdr")

    def consultar_cdr(self, tipo, serie, numero):
        return Cdr("0", "Aceptada", [], b"PK-cdr")


@pytest.fixture()
def sunat(client, admin):
    falso = SunatFalso()
    app.dependency_overrides[api_comprobantes.proveedor] = lambda: (lambda db: falso)
    yield falso
    app.dependency_overrides.pop(api_comprobantes.proveedor, None)


@pytest.fixture()
def base(client, admin):
    cliente = client.post(f"{API}/clientes", headers=admin, json=CLIENTE).json()  # vendedor de las compras
    client.post(f"{API}/caja/abrir", headers=admin, json={"monto_apertura": "5000"})
    return {"cliente": cliente}


def configurar(client, admin):
    r = client.put(f"{API}/configuracion/empresa", headers=admin, json={
        "ruc": RUC, "razon_social": "EMPEÑOS Y PRÉSTAMOS G&V SAC", "nombre_comercial": "G&V",
        "direccion": "Av. Lima 123"})
    assert r.status_code == 200, r.text
    r = client.post(f"{API}/configuracion/sunat/certificado-prueba", headers=admin)
    assert r.status_code == 200, r.text
    client.put(f"{API}/configuracion/parametros", headers=admin, json={"facturacion_electronica_activa": "true"})
    return r.json()


def vender(client, admin, cliente_id=None, precio="236", afectacion=None):
    compra = client.post(f"{API}/compras", headers=admin, json={"cliente_id": 1, "articulos": [
        {"categoria_id": 1, "descripcion": "Parlante JBL", "estado_conservacion": "BUENO", "precio_compra": "100",
         "precio_venta": precio}]}).json()
    pid = compra["productos"][0]["id"]
    return client.post(f"{API}/ventas", headers=admin, json={
        "cliente_id": cliente_id, "lineas": [{"producto_id": pid, "precio": precio}],
        **({"afectacion_igv": afectacion} if afectacion else {})}).json()


def cliente_ruc(client, admin):
    return client.post(f"{API}/clientes", headers=admin, json={
        "tipo_documento": "RUC", "numero_documento": "20601234568", "razon_social": "Comercial Lima SAC"}).json()


def leer(xml: bytes):
    return etree.fromstring(xml)


def texto(raiz, ruta):
    return raiz.findtext(ruta, namespaces=ubl.NS)


def test_configuracion_sunat(client, admin):
    estado = client.get(f"{API}/configuracion/sunat", headers=admin).json()
    assert estado["modo"] == "BETA" and not estado["listo"]
    assert any("RUC" in f for f in estado["faltantes"]) and any("certificado" in f for f in estado["faltantes"])
    # Sin RUC no se genera el certificado de prueba
    assert client.post(f"{API}/configuracion/sunat/certificado-prueba", headers=admin).status_code == 409

    estado = configurar(client, admin)
    assert estado["listo"] and estado["certificado_prueba"] and RUC in estado["certificado_titular"]

    # En producción el certificado de prueba no sirve y hacen falta el usuario y la clave SOL
    r = client.put(f"{API}/configuracion/sunat", headers=admin, json={"modo": "PRODUCCION"}).json()
    assert not r["listo"] and len(r["faltantes"]) == 2
    r = client.put(f"{API}/configuracion/sunat", headers=admin,
                   json={"modo": "PRODUCCION", "usuario_sol": "facturas1", "clave_sol": "Secreta123"}).json()
    assert r["usuario_sol"] == "FACTURAS1" and r["clave_sol_guardada"] and len(r["faltantes"]) == 1
    assert "Secreta123" not in str(r)
    # La clave no se borra si se guarda sin escribirla de nuevo
    r = client.put(f"{API}/configuracion/sunat", headers=admin,
                   json={"modo": "PRODUCCION", "usuario_sol": "facturas1"}).json()
    assert r["clave_sol_guardada"]
    assert client.post(f"{API}/configuracion/sunat/certificado-prueba", headers=admin).status_code == 409

    # Certificado real (.pfx con contraseña)
    from cryptography.hazmat.primitives.serialization import BestAvailableEncryption, pkcs12

    from app.services.sunat import certificado as cert_svc
    prueba = cert_svc.cargar(cert_svc.generar_prueba(RUC, "G&V"), "")
    pfx = pkcs12.serialize_key_and_certificates(b"gyv", prueba.clave_privada, prueba.certificado, None,
                                                BestAvailableEncryption(b"clave-pfx"))
    malo = client.post(f"{API}/configuracion/sunat/certificado", headers=admin,
                       files={"archivo": ("cert.pfx", pfx)}, data={"clave": "otra"})
    assert malo.status_code == 400 and "contraseña" in malo.json()["detail"]
    r = client.post(f"{API}/configuracion/sunat/certificado", headers=admin,
                    files={"archivo": ("cert.pfx", pfx)}, data={"clave": "clave-pfx"}).json()
    assert r["listo"] and not r["certificado_prueba"]


def test_boleta_firmada_y_aceptada(client, admin, base, sunat):
    v = vender(client, admin)
    assert client.post(f"{API}/ventas/{v['id']}/comprobante", headers=admin, json={"tipo": "BOLETA"}).status_code == 409
    configurar(client, admin)
    assert client.post(f"{API}/ventas/{v['id']}/comprobante", headers=admin, json={"tipo": "FACTURA"}).status_code == 400

    r = client.post(f"{API}/ventas/{v['id']}/comprobante", headers=admin, json={"tipo": "BOLETA"})
    assert r.status_code == 201, r.text
    c = r.json()
    assert c["numero_completo"] == "B001-00000001" and c["estado"] == "ACEPTADO" and c["tiene_xml"]
    assert Decimal(c["gravada"]) == Decimal("200.00") and Decimal(c["igv"]) == Decimal("36.00")

    nombre, xml = sunat.enviados[0]
    assert nombre == f"{RUC}-03-B001-1"
    raiz = leer(xml)
    assert texto(raiz, "cbc:ID") == "B001-1" and texto(raiz, "cbc:InvoiceTypeCode") == "03"
    assert texto(raiz, "cac:AccountingCustomerParty/cac:Party/cac:PartyIdentification/cbc:ID") == "-"
    assert texto(raiz, "cac:TaxTotal/cbc:TaxAmount") == "36.00"
    assert texto(raiz, "cac:LegalMonetaryTotal/cbc:PayableAmount") == "236.00"
    assert texto(raiz, "cbc:Note") == "DOSCIENTOS TREINTA Y SEIS CON 00/100 SOLES"
    assert raiz.find("cac:PaymentTerms", ubl.NS) is None  # la forma de pago solo va en facturas
    firma = raiz.find(".//ds:Signature", ubl.NS)
    assert firma.get("Id") == "SignatureSP"
    XMLVerifier().verify(xml, x509_cert=raiz.findtext(".//ds:X509Certificate", namespaces=ubl.NS))

    # XML, CDR y PDF descargables
    assert client.get(f"{API}/comprobantes/{c['id']}/xml", headers=admin).content == xml
    assert client.get(f"{API}/comprobantes/{c['id']}/cdr", headers=admin).content == b"PK-cdr"
    pdf = client.get(f"{API}/comprobantes/{c['id']}/pdf", headers=admin)
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"

    # No se emite dos veces ni se anula la venta con comprobante vigente
    assert client.post(f"{API}/ventas/{v['id']}/comprobante", headers=admin, json={"tipo": "BOLETA"}).status_code == 409
    assert client.post(f"{API}/ventas/{v['id']}/anular", headers=admin, json={"motivo": "Devolución"}).status_code == 409

    # Boleta sin DNI por encima del tope
    v2 = vender(client, admin, precio="800")
    assert client.post(f"{API}/ventas/{v2['id']}/comprobante", headers=admin, json={"tipo": "BOLETA"}).status_code == 400


def test_anulacion_de_boleta_por_resumen_diario(client, admin, base, sunat):
    configurar(client, admin)
    v = vender(client, admin)
    c = client.post(f"{API}/ventas/{v['id']}/comprobante", headers=admin, json={"tipo": "BOLETA"}).json()

    sunat.estado = "98"
    r = client.post(f"{API}/comprobantes/{c['id']}/anular", headers=admin, json={"motivo": "Devolución del cliente"})
    assert r.status_code == 200, r.text
    c = r.json()
    assert c["estado"] == "ANULANDO" and c["resumen_id"].startswith("RC-") and c["ticket"] == "1798667699529"
    nombre, xml = sunat.resumenes[0]
    raiz = leer(xml)
    assert nombre == f"{RUC}-{c['resumen_id']}"
    assert texto(raiz, "sac:SummaryDocumentsLine/cac:Status/cbc:ConditionCode") == "3"
    assert texto(raiz, "sac:SummaryDocumentsLine/cbc:ID") == "B001-1"
    # Mientras la baja está en proceso la venta sigue sin poder anularse
    assert client.post(f"{API}/ventas/{v['id']}/anular", headers=admin, json={"motivo": "Devolución"}).status_code == 409
    assert client.post(f"{API}/comprobantes/{c['id']}/consultar", headers=admin).json()["estado"] == "ANULANDO"

    sunat.estado = "0"
    assert client.post(f"{API}/comprobantes/{c['id']}/consultar", headers=admin).json()["estado"] == "ANULADO"
    assert client.post(f"{API}/ventas/{v['id']}/anular", headers=admin, json={"motivo": "Devolución"}).status_code == 200


def test_factura_baja_rechazada_y_nota_de_credito(client, admin, base, sunat, db_session):
    configurar(client, admin)
    ruc = cliente_ruc(client, admin)
    v = vender(client, admin, cliente_id=ruc["id"])
    f = client.post(f"{API}/ventas/{v['id']}/comprobante", headers=admin, json={"tipo": "FACTURA"}).json()
    assert f["numero_completo"] == "F001-00000001" and f["estado"] == "ACEPTADO"
    raiz = leer(sunat.enviados[-1][1])
    assert texto(raiz, "cac:AccountingCustomerParty/cac:Party/cac:PartyIdentification/cbc:ID") == "20601234568"
    assert raiz.find("cac:AccountingCustomerParty/cac:Party/cac:PartyIdentification/cbc:ID",
                     ubl.NS).get("schemeID") == "6"
    assert texto(raiz, "cac:PaymentTerms/cbc:PaymentMeansID") == "Contado"

    # Baja por comunicación de baja, rechazada por SUNAT: la factura sigue vigente
    sunat.estado = "99"
    c = client.post(f"{API}/comprobantes/{f['id']}/anular", headers=admin, json={"motivo": "Error en la venta"}).json()
    assert c["resumen_id"].startswith("RA-")
    assert texto(leer(sunat.resumenes[-1][1]), "sac:VoidedDocumentsLine/sac:DocumentSerialID") == "F001"
    c = client.post(f"{API}/comprobantes/{f['id']}/consultar", headers=admin).json()
    assert c["estado"] == "ACEPTADO" and "rechazó la baja" in c["descripcion_sunat"]

    # Pasados 7 días ya no se acepta la baja: se emite nota de crédito
    with db_session() as s:
        s.get(Comprobante, f["id"]).fecha_emision -= timedelta(days=8)
        s.commit()
    r = client.post(f"{API}/comprobantes/{f['id']}/anular", headers=admin, json={"motivo": "Error en la venta"})
    assert r.status_code == 409 and "nota de crédito" in r.json()["detail"]

    assert client.post(f"{API}/comprobantes/{f['id']}/nota-credito", headers=admin,
                       json={"motivo_codigo": "09", "motivo": "Otro motivo"}).status_code == 422
    r = client.post(f"{API}/comprobantes/{f['id']}/nota-credito", headers=admin,
                    json={"motivo_codigo": "06", "motivo": "El cliente devolvió el parlante"})
    assert r.status_code == 201, r.text
    nc = r.json()
    assert nc["numero_completo"] == "FC01-00000001" and nc["estado"] == "ACEPTADO"
    assert nc["referencia_numero"] == "F001-00000001" and Decimal(nc["total"]) == Decimal("236.00")
    raiz = leer(sunat.enviados[-1][1])
    assert etree.QName(raiz).localname == "CreditNote"
    assert texto(raiz, "cac:DiscrepancyResponse/cbc:ResponseCode") == "06"
    assert texto(raiz, "cac:BillingReference/cac:InvoiceDocumentReference/cbc:ID") == "F001-1"
    assert raiz.find("cac:CreditNoteLine", ubl.NS) is not None

    # La factura queda anulada por la nota y ya se puede anular la venta
    f = client.get(f"{API}/comprobantes", headers=admin, params={"tipo": "FACTURA"}).json()["items"][0]
    assert f["estado"] == "ANULADO" and "FC01-00000001" in f["motivo_anulacion"]
    assert client.get(f"{API}/ventas/{v['id']}", headers=admin).json()["comprobante"]["numero_completo"] == "F001-00000001"
    assert client.post(f"{API}/comprobantes/{f['id']}/nota-credito", headers=admin,
                       json={"motivo_codigo": "01", "motivo": "Otra vez"}).status_code == 409
    assert client.post(f"{API}/ventas/{v['id']}/anular", headers=admin, json={"motivo": "Devolución"}).status_code == 200
    pdf = client.get(f"{API}/comprobantes/{nc['id']}/pdf", headers=admin)
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"


def test_error_de_conexion_se_reintenta_con_el_mismo_xml(client, admin, base, sunat):
    configurar(client, admin)
    v = vender(client, admin)
    sunat.falla = ErrorSunat("", "No se pudo conectar con SUNAT: timeout")
    c = client.post(f"{API}/ventas/{v['id']}/comprobante", headers=admin, json={"tipo": "BOLETA"}).json()
    assert c["estado"] == "ERROR" and "conectar" in c["descripcion_sunat"] and c["codigo_hash"]
    hash_inicial = c["codigo_hash"]

    sunat.falla = None
    c = client.post(f"{API}/comprobantes/{c['id']}/reintentar", headers=admin).json()
    assert c["estado"] == "ACEPTADO" and c["numero_completo"] == "B001-00000001" and c["intentos"] == 2
    assert c["codigo_hash"] == hash_inicial  # mismo XML firmado

    # Un comprobante que nunca llegó a SUNAT se anula sin comunicación de baja
    v2 = vender(client, admin)
    sunat.falla = ErrorSunat("0109", "El sistema de SUNAT no puede responder")
    c2 = client.post(f"{API}/ventas/{v2['id']}/comprobante", headers=admin, json={"tipo": "BOLETA"}).json()
    assert c2["estado"] == "ERROR"
    c2 = client.post(f"{API}/comprobantes/{c2['id']}/anular", headers=admin, json={"motivo": "No se entregó"}).json()
    assert c2["estado"] == "ANULADO" and not sunat.resumenes


def test_rechazo_de_sunat(client, admin, base, sunat):
    configurar(client, admin)
    v = vender(client, admin)
    sunat.respuesta = "2017"
    c = client.post(f"{API}/ventas/{v['id']}/comprobante", headers=admin, json={"tipo": "BOLETA"}).json()
    assert c["estado"] == "RECHAZADO" and "no existe" in c["descripcion_sunat"]
    # El número rechazado no se reutiliza: se emite otro comprobante con el siguiente
    sunat.respuesta = "0"
    c = client.post(f"{API}/ventas/{v['id']}/comprobante", headers=admin, json={"tipo": "BOLETA"}).json()
    assert c["numero_completo"] == "B001-00000002" and c["estado"] == "ACEPTADO"


def test_sucursal_exonerada_de_igv(client, admin, base, sunat):
    """Ley de la Amazonía: la sucursal exonerada vende sin IGV; las ventas anteriores no cambian."""
    gravada = vender(client, admin)
    assert gravada["afectacion_igv"] == "GRAVADO" and Decimal(gravada["igv"]) == Decimal("36.00")

    s = client.get(f"{API}/sucursales/1", headers=admin).json()
    assert s["codigo_sunat"] == "0000"
    r = client.put(f"{API}/sucursales/1", headers=admin, json={
        **{k: v for k, v in s.items() if k != "id"}, "exonerada_igv": True, "codigo_sunat": "0001"})
    assert r.status_code == 200, r.text
    assert r.json()["exonerada_igv"] is True

    v = vender(client, admin)
    assert v["afectacion_igv"] == "EXONERADO" and Decimal(v["igv"]) == 0 and Decimal(v["total"]) == 236
    assert client.get(f"{API}/ventas/{gravada['id']}", headers=admin).json()["afectacion_igv"] == "GRAVADO"
    assert client.get(f"{API}/ventas/{v['id']}/ticket.pdf", headers=admin).status_code == 200

    configurar(client, admin)
    c = client.post(f"{API}/ventas/{v['id']}/comprobante", headers=admin, json={"tipo": "BOLETA"}).json()
    assert Decimal(c["gravada"]) == 0 and Decimal(c["exonerada"]) == 236 and Decimal(c["igv"]) == 0
    raiz = leer(sunat.enviados[-1][1])
    linea = "cac:InvoiceLine/cac:TaxTotal/cac:TaxSubtotal/cac:TaxCategory"
    assert texto(raiz, f"{linea}/cbc:TaxExemptionReasonCode") == "20"
    assert texto(raiz, f"{linea}/cac:TaxScheme/cbc:ID") == "9997"
    assert texto(raiz, "cac:InvoiceLine/cbc:LineExtensionAmount") == "236.00"
    assert texto(raiz, ".//cac:RegistrationAddress/cbc:AddressTypeCode") == "0001"
    leyendas = {n.get("languageLocaleID"): n.text for n in raiz.findall("cbc:Note", ubl.NS)}
    assert "AMAZONÍA" in leyendas["2001"]


def test_afectacion_elegida_en_la_venta(client, admin, base, sunat):
    """Cada venta puede elegir con IGV o exonerada, sin importar la configuración de la sede."""
    v = vender(client, admin, afectacion="EXONERADO")  # sede gravada, venta exonerada
    assert v["afectacion_igv"] == "EXONERADO" and Decimal(v["igv"]) == 0
    configurar(client, admin)
    c = client.post(f"{API}/ventas/{v['id']}/comprobante", headers=admin, json={"tipo": "BOLETA"}).json()
    assert Decimal(c["exonerada"]) == 236 and Decimal(c["igv"]) == 0

    s = client.get(f"{API}/sucursales/1", headers=admin).json()
    client.put(f"{API}/sucursales/1", headers=admin, json={**{k: x for k, x in s.items() if k != "id"}, "exonerada_igv": True})
    v = vender(client, admin, afectacion="GRAVADO")  # sede exonerada, venta con IGV
    assert v["afectacion_igv"] == "GRAVADO" and Decimal(v["igv"]) == Decimal("36.00")
    assert vender(client, admin)["afectacion_igv"] == "EXONERADO"  # sin elegir: la de la sede
    compra = client.post(f"{API}/compras", headers=admin, json={"cliente_id": 1, "articulos": [
        {"categoria_id": 1, "descripcion": "Reloj", "estado_conservacion": "BUENO", "precio_compra": "10", "precio_venta": "20"}]}).json()
    r = client.post(f"{API}/ventas", headers=admin, json={
        "lineas": [{"producto_id": compra["productos"][0]["id"], "precio": "20"}], "afectacion_igv": "INAFECTO"})
    assert r.status_code == 422


def test_tareas_resuelven_bajas_pendientes(client, admin, base, sunat, db_session):
    from app.services import facturacion

    configurar(client, admin)
    v = vender(client, admin)
    c = client.post(f"{API}/ventas/{v['id']}/comprobante", headers=admin, json={"tipo": "BOLETA"}).json()
    sunat.estado = "98"
    client.post(f"{API}/comprobantes/{c['id']}/anular", headers=admin, json={"motivo": "Devolución del cliente"})
    sunat.estado = "0"
    with db_session() as s:
        assert facturacion.revisar_bajas_pendientes(s, lambda db: sunat) == 1
    assert client.get(f"{API}/comprobantes", headers=admin).json()["items"][0]["estado"] == "ANULADO"


def test_cdr_y_zip():
    from app.services.sunat.cliente import comprimir, leer_cdr

    cdr_xml = (b'<ar:ApplicationResponse xmlns:ar="urn:oasis:names:specification:ubl:schema:xsd:ApplicationResponse-2" '
               b'xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2" '
               b'xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">'
               b'<cbc:Note>4252 - El dato ingresado como atributo @listName es incorrecto</cbc:Note>'
               b'<cac:DocumentResponse><cac:Response><cbc:ResponseCode>0</cbc:ResponseCode>'
               b'<cbc:Description>La Factura numero F001-1, ha sido aceptada</cbc:Description></cac:Response>'
               b'</cac:DocumentResponse></ar:ApplicationResponse>')
    cdr = leer_cdr(comprimir("R-20601234567-01-F001-1", cdr_xml))
    assert cdr.aceptado and cdr.codigo == "0" and "aceptada" in cdr.descripcion and len(cdr.observaciones) == 1
    with zipfile.ZipFile(io.BytesIO(comprimir("x", b"<a/>"))) as z:
        assert z.namelist() == ["x.xml"]


def test_importe_en_letras():
    from app.services.sunat.letras import importe_en_letras

    assert importe_en_letras(Decimal("236")) == "DOSCIENTOS TREINTA Y SEIS CON 00/100 SOLES"
    assert importe_en_letras(Decimal("1001.5")) == "MIL UNO CON 50/100 SOLES"
    assert importe_en_letras(Decimal("21100.99")) == "VEINTIUN MIL CIEN CON 99/100 SOLES"
    assert importe_en_letras(Decimal("0.1")) == "CERO CON 10/100 SOLES"


def test_cliente_varios_y_dni(client, admin, base, sunat):
    configurar(client, admin)
    cli = client.post(f"{API}/clientes", headers=admin, json={**CLIENTE, "numero_documento": "40999888"}).json()
    v = vender(client, admin, cliente_id=cli["id"], precio="800")
    c = client.post(f"{API}/ventas/{v['id']}/comprobante", headers=admin, json={"tipo": "BOLETA"}).json()
    assert c["estado"] == "ACEPTADO"
    ident = leer(sunat.enviados[-1][1]).find("cac:AccountingCustomerParty/cac:Party/cac:PartyIdentification/cbc:ID",
                                            ubl.NS)
    assert ident.text == "40999888" and ident.get("schemeID") == "1"
