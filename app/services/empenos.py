from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.tiempo import ahora
from app.models import Empeno
from app.services.auditoria import registrar
from app.services.calculo import Condiciones, estado_por_fecha, liquidar


def condiciones(e: Empeno) -> Condiciones:
    return Condiciones(
        capital=e.capital_pendiente,
        tasa_interes_mensual=e.tasa_interes_mensual,
        tasa_mora_diaria=e.tasa_mora_diaria,
        dias_minimos_cobro=e.dias_minimos_cobro,
        dias_gracia=e.dias_gracia,
        fecha_inicio=e.fecha_inicio,
        fecha_vencimiento=e.fecha_vencimiento,
    )


def liquidacion(e: Empeno, fecha: date | None = None):
    return liquidar(condiciones(e), fecha or ahora().date())


def sincronizar_estados(db: Session, hoy: date | None = None) -> int:
    """Actualiza VIGENTE → VENCIDO → REMATE según la fecha. Idempotente; se llama al consultar.

    Al pasar a remate, los artículos quedan disponibles para venta (módulo de inventario).
    """
    hoy = hoy or ahora().date()
    pendientes = db.scalars(
        select(Empeno).where(Empeno.estado.in_(("VIGENTE", "VENCIDO")), Empeno.fecha_vencimiento < hoy)
    ).all()
    cambios = 0
    for e in pendientes:
        nuevo = estado_por_fecha(e.fecha_vencimiento, e.dias_gracia, hoy)
        if nuevo == e.estado:
            continue
        e.estado = nuevo
        cambios += 1
        if nuevo == "REMATE":
            e.fecha_cierre = ahora()
            for a in e.articulos:
                if a.estado == "EN_CUSTODIA":
                    a.estado = "EN_REMATE"
            registrar(db, request=None, usuario=None, accion="REMATE_AUTOMATICO", entidad="empenos",
                      entidad_id=e.id, descripcion=f"{e.codigo}: venció el periodo de gracia")
    from app.services.inventario import ingresar_remates

    db.flush()  # la sesión no hace autoflush: la consulta de remates debe ver los cambios de arriba
    remates = ingresar_remates(db)
    cambios += remates
    if remates:
        from app.services import eventos

        eventos.aviso(db, "Artículos en remate",
                      f"{remates} artículo{'s' if remates != 1 else ''} pasaron al inventario: fije su precio de venta",
                      enlace="/inventario", permiso="inventario.editar")
    if cambios:
        db.commit()
    return cambios
