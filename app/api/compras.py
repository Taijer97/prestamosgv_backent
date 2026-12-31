from datetime import date, datetime, time
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.sedes import en_sede, exigir_misma_sede, sede_para_operar
from app.core.deps import requiere
from app.core.tiempo import ahora
from app.models import ArticuloEmpeno, Categoria, Cliente, Compra, Empeno, ProductoInventario, Usuario
from app.schemas.comercial import AnularIn, CompraIn, CompraOut
from app.schemas.comun import Pagina, paginar
from app.services import caja as caja_svc
from app.services import pdf
from app.services.auditoria import registrar
from app.services.correlativos import siguiente

router = APIRouter(prefix="/compras", tags=["Compras"])


@router.get("/verificar-serie/{serie}")
def verificar_serie(serie: str, db: Session = Depends(get_db), actual: Usuario = Depends(requiere("compras.crear"))):
    """Busca la serie/IMEI en empeños e inventario: ayuda a detectar artículos repetidos o de dudosa procedencia."""
    serie = serie.strip()
    variantes = {serie, serie.upper(), serie.replace(" ", "").replace("-", ""), serie.upper().replace(" ", "")}
    coincidencias = []
    for a in db.scalars(select(ArticuloEmpeno).join(Empeno).where(ArticuloEmpeno.serie.in_(variantes))):
        coincidencias.append({"tipo": "EMPENO", "codigo": a.empeno.codigo, "estado": a.empeno.estado,
                              "descripcion": a.descripcion})
    for p in db.scalars(select(ProductoInventario).where(ProductoInventario.serie.in_(variantes))):
        coincidencias.append({"tipo": "INVENTARIO", "codigo": p.codigo, "estado": p.estado, "descripcion": p.descripcion})
    return coincidencias


@router.get("", response_model=Pagina[CompraOut])
def listar(
    q: str | None = Query(None, max_length=100), desde: date | None = None, hasta: date | None = None,
    pagina: int = Query(1, ge=1), tamano: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db), actual: Usuario = Depends(requiere("compras.ver")),
):
    consulta = (select(Compra).join(Cliente).where(*en_sede(actual, Compra.sucursal_id))
                .order_by(Compra.fecha.desc(), Compra.id.desc()))
    if q:
        patron = f"%{q.strip()}%"
        consulta = consulta.where(or_(Compra.codigo.ilike(patron), Cliente.numero_documento.ilike(patron),
                                      Cliente.nombres.ilike(patron), Cliente.apellido_paterno.ilike(patron)))
    if desde:
        consulta = consulta.where(Compra.fecha >= datetime.combine(desde, time.min))
    if hasta:
        consulta = consulta.where(Compra.fecha <= datetime.combine(hasta, time.max))
    items, total = paginar(db, consulta, pagina, tamano)
    return Pagina(items=items, total=total, pagina=pagina, tamano=tamano)


@router.get("/{compra_id}", response_model=CompraOut)
def obtener(compra_id: int, db: Session = Depends(get_db), actual: Usuario = Depends(requiere("compras.ver"))):
    c = db.get(Compra, compra_id)
    if c is None:
        raise HTTPException(404, "Compra no encontrada")
    exigir_misma_sede(db, actual, c.sucursal_id, "Esta compra")
    return c


@router.post("", response_model=CompraOut, status_code=201)
def comprar(datos: CompraIn, request: Request, db: Session = Depends(get_db),
            actual: Usuario = Depends(requiere("compras.crear"))):
    sede_id = sede_para_operar(actual)
    vendedor = db.get(Cliente, datos.cliente_id)
    if vendedor is None or not vendedor.activo:
        raise HTTPException(400, "Vendedor no encontrado o inactivo")
    if vendedor.en_lista_negra:
        raise HTTPException(409, f"Vendedor en lista negra: {vendedor.motivo_lista_negra}")
    ids = {a.categoria_id for a in datos.articulos}
    if len(list(db.scalars(select(Categoria.id).where(Categoria.id.in_(ids), Categoria.activo.is_(True))))) != len(ids):
        raise HTTPException(400, "Una de las categorías no existe o está inactiva")
    sesion = caja_svc.exigir_caja(db, actual)
    metodo = caja_svc.validar_metodo(db, datos.metodo_pago, datos.referencia)
    total = sum((a.precio_compra for a in datos.articulos), Decimal("0"))
    if metodo.es_efectivo:
        disponible = Decimal(caja_svc.resumen(db, sesion)["efectivo_esperado"])
        if total > disponible:
            raise HTTPException(400, f"Efectivo insuficiente en caja (disponible S/ {disponible})")

    c = Compra(codigo=siguiente(db, sede_id, "COMPRA"), sucursal_id=sede_id,
               cliente_id=vendedor.id, usuario_id=actual.id, sesion_caja_id=sesion.id, total=total,
               metodo_pago=metodo.codigo, referencia=datos.referencia, observaciones=datos.observaciones)
    db.add(c)
    db.flush()
    for a in datos.articulos:
        campos = a.model_dump(exclude={"precio_compra", "precio_venta"})
        db.add(ProductoInventario(
            codigo=siguiente(db, sede_id, "INVENTARIO"), sucursal_id=sede_id, origen="COMPRA",
            compra_id=c.id, costo=a.precio_compra, precio_venta=a.precio_venta,
            precio_minimo=a.precio_compra if a.precio_venta else None,
            estado="DISPONIBLE" if a.precio_venta else "POR_PRECIAR", fecha_ingreso=ahora(), **campos,
        ))
    caja_svc.registrar(db, sesion=sesion, usuario=actual, tipo="EGRESO", concepto="COMPRA_ARTICULO",
                       descripcion=f"Compra {c.codigo} a {vendedor.nombre_completo}", monto=total,
                       metodo_pago=metodo.codigo, referencia=datos.referencia)
    registrar(db, request=request, usuario=actual, accion="COMPRAR", entidad="compras", entidad_id=c.id,
              descripcion=f"{c.codigo}: {len(datos.articulos)} artículo(s) por S/ {total} a {vendedor.nombre_completo}")
    db.commit()
    db.refresh(c)
    return c


@router.post("/{compra_id}/anular", response_model=CompraOut)
def anular(compra_id: int, datos: AnularIn, request: Request, db: Session = Depends(get_db),
           actual: Usuario = Depends(requiere("compras.anular"))):
    c = db.scalar(select(Compra).where(Compra.id == compra_id).with_for_update())
    if c is None:
        raise HTTPException(404, "Compra no encontrada")
    exigir_misma_sede(db, actual, c.sucursal_id, "Esta compra")
    if c.estado != "REGISTRADA":
        raise HTTPException(409, "La compra ya está anulada")
    if any(p.estado not in ("POR_PRECIAR", "DISPONIBLE") for p in c.productos):
        raise HTTPException(409, "No se puede anular: algún artículo ya fue vendido, apartado o dado de baja")
    sesion = caja_svc.exigir_caja(db, actual)
    c.estado = "ANULADA"
    c.motivo_anulacion = datos.motivo
    for p in c.productos:
        p.estado = "BAJA"
        p.motivo_baja = f"Compra anulada: {datos.motivo}"
    caja_svc.registrar(db, sesion=sesion, usuario=actual, tipo="INGRESO", concepto="ANULACION_COMPRA",
                       descripcion=f"Anulación {c.codigo}: {datos.motivo}", monto=c.total, metodo_pago=c.metodo_pago)
    registrar(db, request=request, usuario=actual, accion="ANULAR", entidad="compras", entidad_id=c.id,
              descripcion=f"{c.codigo}: {datos.motivo}")
    db.commit()
    return c


@router.get("/{compra_id}/constancia.pdf")
def constancia(compra_id: int, db: Session = Depends(get_db), actual: Usuario = Depends(requiere("compras.ver"))):
    c = db.get(Compra, compra_id)
    if c is None:
        raise HTTPException(404, "Compra no encontrada")
    exigir_misma_sede(db, actual, c.sucursal_id, "Esta compra")
    return Response(pdf.constancia_compra(db, c), media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{c.codigo}.pdf"'})


@router.get("/{compra_id}/declaracion-jurada.pdf")
def declaracion_jurada(compra_id: int, db: Session = Depends(get_db), actual: Usuario = Depends(requiere("compras.ver"))):
    c = db.get(Compra, compra_id)
    if c is None:
        raise HTTPException(404, "Compra no encontrada")
    exigir_misma_sede(db, actual, c.sucursal_id, "Esta compra")
    return Response(pdf.declaracion_jurada_compra(db, c), media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="declaracion-jurada-{c.codigo}.pdf"'})
