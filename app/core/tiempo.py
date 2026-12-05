from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.core.config import settings

_ZONA = ZoneInfo(settings.TIMEZONE)

# Desfase de reloj: siempre 0 en operación normal. Solo el generador de datos de demostración (app.demo)
# lo cambia para simular operaciones en fechas pasadas con toda la lógica del sistema.
_desfase = timedelta(0)


def ahora() -> datetime:
    """Fecha y hora local del negocio (America/Lima), sin tzinfo para guardarla en DATETIME."""
    return (datetime.now(_ZONA).replace(tzinfo=None) + _desfase).replace(microsecond=0)


def fijar_desfase(desfase: timedelta) -> None:
    global _desfase
    _desfase = desfase
