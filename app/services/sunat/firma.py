"""Firma digital XMLDSig (enveloped, RSA-SHA256) dentro de ext:ExtensionContent, como exige SUNAT."""

from lxml import etree
from signxml import XMLSigner, methods

from app.services.sunat.certificado import Certificado
from app.services.sunat.ubl import FIRMA_ID, NS

DS = NS["ds"]
C14N = "http://www.w3.org/TR/2001/REC-xml-c14n-20010315"


def firmar(raiz: etree._Element, cert: Certificado) -> tuple[bytes, str]:
    """Devuelve el XML firmado (UTF-8, con declaración) y el valor resumen (DigestValue) para el QR y el PDF."""
    contenido = raiz.find(".//ext:ExtensionContent", NS)
    for anterior in list(contenido):
        contenido.remove(anterior)
    etree.SubElement(contenido, f"{{{DS}}}Signature", Id="placeholder")  # signxml la reemplaza por la firma
    firmador = XMLSigner(method=methods.enveloped, signature_algorithm="rsa-sha256", digest_algorithm="sha256",
                         c14n_algorithm=C14N)
    firmado = firmador.sign(raiz, key=cert.clave_privada, cert=cert.pem, always_add_key_value=False)
    firma = firmado.find(f".//{{{DS}}}Signature")
    firma.set("Id", FIRMA_ID)  # el atributo no forma parte de lo firmado (transformación enveloped)
    resumen = firmado.find(f".//{{{DS}}}DigestValue").text
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + etree.tostring(firmado, encoding="UTF-8"), resumen
