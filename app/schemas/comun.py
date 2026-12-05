from typing import Annotated, Generic, TypeVar

from pydantic import BaseModel, BeforeValidator, ConfigDict
from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

T = TypeVar("T")


def _limpiar(v):
    """Quita espacios y convierte cadenas vacías en None."""
    if isinstance(v, str):
        v = v.strip()
        return v or None
    return v


# Texto opcional: "  " -> None
TextoOpc = Annotated[str | None, BeforeValidator(_limpiar)]


class Esquema(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Ref(Esquema):
    id: int
    nombre: str


class Pagina(BaseModel, Generic[T]):
    items: list[T]
    total: int
    pagina: int
    tamano: int


class Mensaje(BaseModel):
    mensaje: str


def paginar(db: Session, consulta: Select, pagina: int, tamano: int) -> tuple[list, int]:
    total = db.scalar(select(func.count()).select_from(consulta.order_by(None).subquery())) or 0
    items = db.scalars(consulta.offset((pagina - 1) * tamano).limit(tamano)).unique().all()
    return list(items), total
