"""Cifrado simétrico (Fernet) de los secretos de SUNAT guardados en la base de datos."""

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings


def _fernet() -> Fernet:
    secreto = settings.CLAVE_CIFRADO or settings.SECRET_KEY
    clave = hashlib.sha256(f"gyv-sunat:{secreto}".encode()).digest()
    return Fernet(base64.urlsafe_b64encode(clave))


def cifrar(datos: bytes | str) -> bytes:
    if isinstance(datos, str):
        datos = datos.encode()
    return _fernet().encrypt(datos)


def descifrar(datos: bytes) -> bytes:
    try:
        return _fernet().decrypt(datos)
    except InvalidToken:
        raise ValueError("No se pudieron descifrar las credenciales de SUNAT (¿cambió CLAVE_CIFRADO o SECRET_KEY?). "
                         "Vuelva a cargar el certificado y la clave SOL en Configuración.") from None
