from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ArticuloEmpeno, Empeno, InventarioFoto, Parametro, ProductoInventario
from app.services.auditoria import registrar
from app.services.calculo import redondear
from app.services.correlativos import siguiente
from app.services import parametros

CERO = Decimal("0")


def _param(db: Session, clave: str, defecto: str) -> str:
    return parametros.valor(db, clave, defecto)


def ingresar_remates(db: Session) -> int:
    """Pasa al inventario los artículos de empeños en remate que aún no estén ahí. Idempotente.

    Costo = capital pendiente del empeño repartido según la tasación de cada artículo.
    Precio sugerido = tasación × (1 + margen configurado). Queda POR_PRECIAR hasta que alguien lo revise.
    """
    pendientes = db.scalars(
        select(ArticuloEmpeno)
        .join(Empeno)
        .where(ArticuloEmpeno.estado == "EN_REMATE")
        .where(~ArticuloEmpeno.id.in_(
            select(ProductoInventario.articulo_empeno_id).where(ProductoInventario.articulo_empeno_id.is_not(None))
        ))
    ).all()
    if not pendientes:
        return 0
    margen = Decimal(_param(db, "inventario_margen_remate", "0"))
    for a in pendientes:
        e = a.empeno
        total_tasacion = sum((x.valor_tasacion for x in e.articulos), CERO) or Decimal(1)
        costo = redondear(e.capital_pendiente * a.valor_tasacion / total_tasacion)
        sugerido = redondear(a.valor_tasacion * (1 + margen / 100))
        p = ProductoInventario(
            codigo=siguiente(db, e.sucursal_id, "INVENTARIO"),
            sucursal_id=e.sucursal_id, categoria_id=a.categoria_id, descripcion=a.descripcion, marca=a.marca,
            modelo=a.modelo, tipo_identificador=a.tipo_identificador, serie=a.serie, color=a.color, estado_conservacion=a.estado_conservacion,
            accesorios=a.accesorios, observaciones=a.observaciones, origen="REMATE", articulo_empeno_id=a.id,
            costo=costo, precio_venta=sugerido, precio_minimo=max(costo, CERO), estado="POR_PRECIAR",
            fotos=[InventarioFoto(carpeta="articulos", archivo=f.archivo) for f in a.fotos],
        )
        db.add(p)
        db.flush()
        registrar(db, request=None, usuario=None, accion="INGRESO_REMATE", entidad="inventario", entidad_id=p.id,
                  descripcion=f"{p.codigo} desde empeño {e.codigo}: {a.descripcion} (costo S/ {costo})")
    return len(pendientes)


def exigir_vendible(p: ProductoInventario, sucursal_id: int | None) -> None:
    from fastapi import HTTPException

    if p.estado != "DISPONIBLE":
        mensajes = {"POR_PRECIAR": "aún no tiene precio revisado", "APARTADO": "está apartado",
                    "VENDIDO": "ya fue vendido", "BAJA": "fue dado de baja"}
        raise HTTPException(409, f"{p.codigo} {mensajes.get(p.estado, 'no está disponible')}")
    if sucursal_id is not None and p.sucursal_id != sucursal_id:
        raise HTTPException(409, f"{p.codigo} pertenece a otra sucursal")
