from collections import defaultdict
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import CajaMovimiento, CajaSesion, MetodoPago, Usuario


def sesion_abierta(db: Session, usuario: Usuario, bloquear: bool = False) -> CajaSesion | None:
    consulta = select(CajaSesion).where(CajaSesion.usuario_id == usuario.id, CajaSesion.estado == "ABIERTA")
    if bloquear:
        consulta = consulta.with_for_update()
    return db.scalar(consulta)


def exigir_caja(db: Session, usuario: Usuario) -> CajaSesion:
    sesion = sesion_abierta(db, usuario)
    if sesion is None:
        raise HTTPException(409, "Debe abrir su caja antes de registrar operaciones de dinero")
    if usuario.sede_activa_id is not None and sesion.sucursal_id != usuario.sede_activa_id:
        raise HTTPException(409, f"Su caja abierta es de la sede {sesion.sucursal.nombre}. Cámbiese a esa sede "
                                 "o cierre la caja para operar en esta.")
    return sesion


def validar_metodo(db: Session, codigo: str, referencia: str | None) -> MetodoPago:
    metodo = db.get(MetodoPago, codigo)
    if metodo is None or not metodo.activo:
        raise HTTPException(400, "Método de pago no válido")
    if metodo.requiere_referencia and not referencia:
        raise HTTPException(400, f"Indique el número de operación de {metodo.nombre}")
    return metodo


def registrar(
    db: Session,
    *,
    sesion: CajaSesion,
    usuario: Usuario,
    tipo: str,
    concepto: str,
    descripcion: str,
    monto: Decimal,
    metodo_pago: str,
    referencia: str | None = None,
    empeno_id: int | None = None,
    pago_empeno_id: int | None = None,
) -> CajaMovimiento:
    mov = CajaMovimiento(
        sesion_id=sesion.id,
        usuario_id=usuario.id,
        tipo=tipo,
        concepto=concepto,
        descripcion=descripcion[:250],
        monto=monto,
        metodo_pago=metodo_pago,
        referencia=referencia,
        empeno_id=empeno_id,
        pago_empeno_id=pago_empeno_id,
    )
    db.add(mov)
    db.flush()
    return mov


def resumen(db: Session, sesion: CajaSesion) -> dict:
    """Totales de la sesión por método de pago y efectivo esperado en caja."""
    metodos = {m.codigo: m for m in db.scalars(select(MetodoPago))}
    por_metodo: dict[str, dict[str, Decimal]] = defaultdict(lambda: {"ingresos": Decimal("0"), "egresos": Decimal("0")})
    for m in sesion.movimientos:
        clave = "ingresos" if m.tipo == "INGRESO" else "egresos"
        por_metodo[m.metodo_pago][clave] += m.monto

    efectivo = sesion.monto_apertura
    detalle = []
    for codigo, tot in por_metodo.items():
        metodo = metodos.get(codigo)
        neto = tot["ingresos"] - tot["egresos"]
        if metodo and metodo.es_efectivo:
            efectivo += neto
        detalle.append(
            {
                "metodo": codigo,
                "nombre": metodo.nombre if metodo else codigo,
                "es_efectivo": bool(metodo and metodo.es_efectivo),
                "ingresos": str(tot["ingresos"]),
                "egresos": str(tot["egresos"]),
                "neto": str(neto),
            }
        )
    total_ing = sum((t["ingresos"] for t in por_metodo.values()), Decimal("0"))
    total_egr = sum((t["egresos"] for t in por_metodo.values()), Decimal("0"))
    return {
        "monto_apertura": str(sesion.monto_apertura),
        "total_ingresos": str(total_ing),
        "total_egresos": str(total_egr),
        "efectivo_esperado": str(efectivo),
        "por_metodo": sorted(detalle, key=lambda d: (not d["es_efectivo"], d["nombre"])),
    }
