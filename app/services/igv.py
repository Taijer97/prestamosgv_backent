"""Afectación al IGV de las ventas según la sucursal.

Las sucursales ubicadas en la Amazonía (Ley 27037, Ley de Promoción de la Inversión en la Amazonía) pueden
estar exoneradas del IGV: se marca en la ficha de la sucursal. En ese caso las ventas no llevan IGV y los
comprobantes se emiten como operación exonerada con la leyenda correspondiente.
"""

from decimal import Decimal

from sqlalchemy.orm import Session

from app.models import Sucursal
from app.services import parametros
from app.services.calculo import redondear

LEYENDA_AMAZONIA = "BIENES TRANSFERIDOS EN LA AMAZONÍA REGIÓN SELVA PARA SER CONSUMIDOS EN LA MISMA"
CERO = Decimal("0")


def tasa(db: Session) -> Decimal:
    return Decimal(parametros.valor(db, "igv_porcentaje", "18"))


def afectacion(db: Session, sucursal_id: int) -> str:
    s = db.get(Sucursal, sucursal_id)
    return "EXONERADO" if s and s.exonerada_igv else "GRAVADO"


def igv_incluido(db: Session, total: Decimal, afectacion_igv: str) -> Decimal:
    """IGV contenido en un precio final (los precios de venta incluyen IGV)."""
    if afectacion_igv == "EXONERADO":
        return CERO
    t = tasa(db)
    return redondear(total - total / (1 + t / 100))


def leyenda(db: Session, sucursal_id: int) -> str:
    s = db.get(Sucursal, sucursal_id)
    return (s.leyenda_exoneracion if s and s.leyenda_exoneracion else LEYENDA_AMAZONIA)
