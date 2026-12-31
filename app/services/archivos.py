import re
import uuid
from pathlib import Path

from fastapi import HTTPException, UploadFile

from app.core.config import settings

TIPOS_IMAGEN = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
# Firmas binarias para no confiar solo en el content-type que envía el navegador
FIRMAS = {
    ".jpg": [b"\xff\xd8\xff"],
    ".png": [b"\x89PNG\r\n\x1a\n"],
    ".webp": [b"RIFF"],
}
NOMBRE_VALIDO = re.compile(r"^[a-f0-9]{32}\.(jpg|png|webp)$")


def carpeta(subcarpeta: str) -> Path:
    ruta = Path(settings.UPLOAD_DIR) / subcarpeta
    ruta.mkdir(parents=True, exist_ok=True)
    return ruta


async def guardar_imagen(archivo: UploadFile, subcarpeta: str, max_mb: int | None = None) -> str:
    extension = TIPOS_IMAGEN.get(archivo.content_type or "")
    if not extension:
        raise HTTPException(400, "Formato no permitido. Use JPG, PNG o WEBP.")
    limite = max_mb or settings.MAX_UPLOAD_MB
    contenido = await archivo.read(limite * 1024 * 1024 + 1)
    if len(contenido) > limite * 1024 * 1024:
        raise HTTPException(400, f"El archivo supera {limite} MB.")
    if not any(contenido.startswith(f) for f in FIRMAS[extension]):
        raise HTTPException(400, "El archivo no es una imagen válida.")
    nombre = f"{uuid.uuid4().hex}{extension}"
    (carpeta(subcarpeta) / nombre).write_bytes(contenido)
    return nombre


def ruta_segura(subcarpeta: str, nombre: str) -> Path:
    if not NOMBRE_VALIDO.match(nombre):
        raise HTTPException(404, "Archivo no encontrado")
    ruta = carpeta(subcarpeta) / nombre
    if not ruta.is_file():
        raise HTTPException(404, "Archivo no encontrado")
    return ruta


def eliminar(subcarpeta: str, nombre: str | None) -> None:
    if nombre and NOMBRE_VALIDO.match(nombre):
        (carpeta(subcarpeta) / nombre).unlink(missing_ok=True)
