"""Certificado digital (.pfx / .p12) con el que se firman los comprobantes."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID


@dataclass
class Certificado:
    clave_privada: rsa.RSAPrivateKey
    certificado: x509.Certificate

    @property
    def pem(self) -> str:
        return self.certificado.public_bytes(serialization.Encoding.PEM).decode()

    @property
    def titular(self) -> str:
        nombre = self.certificado.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
        return (nombre[0].value if nombre else self.certificado.subject.rfc4514_string())[:250]

    @property
    def vence(self) -> datetime:
        return self.certificado.not_valid_after_utc.replace(tzinfo=None)


def cargar(pfx: bytes, clave: str) -> Certificado:
    """Abre el .pfx con su contraseña. Lanza ValueError con un mensaje para el usuario si no es válido."""
    try:
        llave, cert, _ = pkcs12.load_key_and_certificates(pfx, clave.encode() if clave else None)
    except ValueError:
        raise ValueError("No se pudo abrir el certificado: revise el archivo .pfx y su contraseña") from None
    if llave is None or cert is None:
        raise ValueError("El archivo no contiene la clave privada y el certificado")
    if not isinstance(llave, rsa.RSAPrivateKey):
        raise ValueError("El certificado debe tener una clave RSA")
    return Certificado(llave, cert)


def generar_prueba(ruc: str, razon_social: str) -> bytes:
    """Certificado autofirmado (sin contraseña) para el entorno beta de SUNAT, que no valida al emisor."""
    llave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nombre = x509.Name([
        x509.NameAttribute(NameOID.COUNTRY_NAME, "PE"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, (razon_social or "Empresa de prueba")[:64]),
        x509.NameAttribute(NameOID.COMMON_NAME, f"PRUEBA {ruc}"[:64]),
    ])
    ahora = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(nombre).issuer_name(nombre).public_key(llave.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(ahora - timedelta(days=1))
            .not_valid_after(ahora + timedelta(days=365)).sign(llave, hashes.SHA256()))
    return pkcs12.serialize_key_and_certificates(b"prueba", llave, cert, None, serialization.NoEncryption())
