from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Correlativo, Sucursal

PREFIJOS = {"EMPENO": "E", "PAGO_EMPENO": "P", "PRESTAMO": "PR", "PAGO_PRESTAMO": "PP", "INVENTARIO": "I", "VENTA": "V", "COMPRA": "C",
            "APARTADO": "A", "PAGO_APARTADO": "AB", "GASTO": "G"}


def siguiente_numero(db: Session, sucursal_id: int, tipo: str) -> int:
    """Siguiente número entero de una serie (comprobantes electrónicos)."""
    fila = db.scalar(
        select(Correlativo).where(Correlativo.sucursal_id == sucursal_id, Correlativo.tipo == tipo).with_for_update()
    )
    if fila is None:
        fila = Correlativo(sucursal_id=sucursal_id, tipo=tipo, ultimo=0)
        db.add(fila)
    fila.ultimo += 1
    db.flush()
    return fila.ultimo


def siguiente(db: Session, sucursal_id: int, tipo: str) -> str:
    """Devuelve el siguiente código (p. ej. PRINCIPAL-E000001). Bloquea la fila para evitar duplicados."""
    fila = db.scalar(
        select(Correlativo)
        .where(Correlativo.sucursal_id == sucursal_id, Correlativo.tipo == tipo)
        .with_for_update()
    )
    if fila is None:
        fila = Correlativo(sucursal_id=sucursal_id, tipo=tipo, ultimo=0)
        db.add(fila)
    fila.ultimo += 1
    db.flush()
    codigo_sucursal = db.get(Sucursal, sucursal_id).codigo
    return f"{codigo_sucursal}-{PREFIJOS[tipo]}{fila.ultimo:06d}"
