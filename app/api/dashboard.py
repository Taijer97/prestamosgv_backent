from datetime import datetime, time, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import usuario_actual
from app.core.sedes import en_sede, en_sede_de
from app.core.tiempo import ahora
from app.models import Apartado, Cliente, CuotaPrestamo, ProductoInventario, Venta, Empeno, PagoEmpeno, PagoPrestamo, Prestamo, Sucursal, Usuario
from app.services.caja import resumen as resumen_caja
from app.services.caja import sesion_abierta
from app.services.empenos import sincronizar_estados

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])


@router.get("/resumen")
def resumen(db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)):
    """Indicadores visibles según los permisos del usuario."""

    def valor(consulta):
        return db.scalar(consulta) or 0

    hoy = ahora().date()
    inicio_dia = datetime.combine(hoy, time.min)
    datos: dict = {}
    if usuario.tiene_permiso("clientes.ver"):
        inicio_mes = datetime.combine(hoy.replace(day=1), time.min)
        datos["clientes_activos"] = valor(select(func.count()).select_from(Cliente).where(Cliente.activo.is_(True)))
        datos["clientes_nuevos_mes"] = valor(
            select(func.count()).select_from(Cliente).where(Cliente.creado_en >= inicio_mes)
        )
        datos["clientes_lista_negra"] = valor(
            select(func.count()).select_from(Cliente).where(Cliente.en_lista_negra.is_(True))
        )
    # Clientes son comunes a todas las sedes; lo demás es de la sede activa (o de todas en la vista consolidada)
    sede_e = en_sede(usuario, Empeno.sucursal_id)
    sede_p = en_sede(usuario, Prestamo.sucursal_id)
    if usuario.tiene_permiso("empenos.ver"):
        sincronizar_estados(db, hoy)
        activos = and_(Empeno.estado.in_(("VIGENTE", "VENCIDO")), *sede_e)
        datos["empenos_activos"] = valor(select(func.count()).select_from(Empeno).where(activos))
        datos["capital_colocado"] = str(valor(select(func.sum(Empeno.capital_pendiente)).where(activos)))
        datos["empenos_en_gracia"] = valor(select(func.count()).select_from(Empeno).where(Empeno.estado == "VENCIDO", *sede_e))
        datos["vencen_7_dias"] = valor(
            select(func.count()).select_from(Empeno).where(
                Empeno.estado == "VIGENTE", Empeno.fecha_vencimiento <= hoy + timedelta(days=7), *sede_e
            )
        )
        datos["empenos_remate"] = valor(select(func.count()).select_from(Empeno).where(Empeno.estado == "REMATE", *sede_e))
        datos["empenos_hoy"] = valor(select(func.count()).select_from(Empeno).where(Empeno.fecha >= inicio_dia, *sede_e))
        pagos_hoy = (PagoEmpeno.fecha >= inicio_dia, *en_sede_de(usuario, PagoEmpeno.empeno_id, Empeno))
        datos["cobrado_hoy"] = str(valor(select(func.sum(PagoEmpeno.total)).where(*pagos_hoy)))
        datos["pagos_empenos_hoy"] = valor(select(func.count()).select_from(PagoEmpeno).where(*pagos_hoy))
    if usuario.tiene_permiso("prestamos.ver"):
        vigente = and_(Prestamo.estado == "VIGENTE", *sede_p)
        datos["prestamos_vigentes"] = valor(select(func.count()).select_from(Prestamo).where(vigente))
        datos["cartera_prestamos"] = str(valor(select(func.sum(Prestamo.saldo_capital)).where(vigente)))
        datos["prestamos_pendientes"] = valor(select(func.count()).select_from(Prestamo).where(
            Prestamo.estado.in_(("SOLICITADO", "APROBADO")), *sede_p))
        vencidas = select(CuotaPrestamo.prestamo_id).join(Prestamo).where(
            vigente, CuotaPrestamo.estado != "PAGADA", CuotaPrestamo.fecha_vencimiento < hoy)
        datos["prestamos_atrasados"] = valor(select(func.count()).select_from(vencidas.distinct().subquery()))
        datos["cuotas_hoy"] = valor(select(func.count()).select_from(CuotaPrestamo).join(Prestamo).where(
            vigente, CuotaPrestamo.estado != "PAGADA", CuotaPrestamo.fecha_vencimiento == hoy))
        cobros_hoy = (PagoPrestamo.fecha >= inicio_dia, *en_sede_de(usuario, PagoPrestamo.prestamo_id, Prestamo))
        datos["cobrado_prestamos_hoy"] = str(valor(select(func.sum(PagoPrestamo.total)).where(*cobros_hoy)))
        datos["pagos_prestamos_hoy"] = valor(select(func.count()).select_from(PagoPrestamo).where(*cobros_hoy))
    if usuario.tiene_permiso("ventas.ver"):
        datos["ventas_hoy"] = str(valor(select(func.sum(Venta.total)).where(
            Venta.fecha >= inicio_dia, Venta.estado == "COMPLETADA", *en_sede(usuario, Venta.sucursal_id))))
    if usuario.tiene_permiso("inventario.editar"):
        datos["inventario_por_preciar"] = valor(select(func.count()).select_from(ProductoInventario).where(
            ProductoInventario.estado == "POR_PRECIAR", *en_sede(usuario, ProductoInventario.sucursal_id)))
    if usuario.tiene_permiso("apartados.ver"):
        datos["apartados_vencidos"] = valor(select(func.count()).select_from(Apartado).where(
            Apartado.estado == "VIGENTE", Apartado.fecha_limite < hoy, *en_sede(usuario, Apartado.sucursal_id)))
    if usuario.tiene_permiso("caja.operar"):
        s = sesion_abierta(db, usuario)
        datos["caja_abierta"] = s is not None
        if s:
            datos["caja_efectivo"] = resumen_caja(db, s)["efectivo_esperado"]
    if usuario.tiene_permiso("usuarios.ver"):
        datos["usuarios_activos"] = valor(select(func.count()).select_from(Usuario).where(Usuario.activo.is_(True)))
    if usuario.tiene_permiso("sucursales.ver"):
        datos["sucursales_activas"] = valor(
            select(func.count()).select_from(Sucursal).where(Sucursal.activa.is_(True))
        )
    return datos


MESES = ["Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Set", "Oct", "Nov", "Dic"]


@router.get("/movimiento")
def movimiento(meses: int = Query(7, ge=2, le=24), db: Session = Depends(get_db),
               usuario: Usuario = Depends(usuario_actual)):
    """Monto colocado por mes (préstamos desembolsados y empeños otorgados), sin anulados."""
    hoy = ahora().date()
    lista = []
    anio, mes = hoy.year, hoy.month
    for _ in range(meses):
        lista.append((anio, mes))
        anio, mes = (anio - 1, 12) if mes == 1 else (anio, mes - 1)
    lista.reverse()
    inicio = datetime(lista[0][0], lista[0][1], 1)

    def por_mes(columna_fecha, columna_monto, *filtro):
        mes_ = func.extract("month", columna_fecha)
        anio_ = func.extract("year", columna_fecha)
        filas = db.execute(select(anio_, mes_, func.coalesce(func.sum(columna_monto), 0))
                           .where(columna_fecha >= inicio, *filtro).group_by(anio_, mes_)).all()
        return {(int(a), int(m)): float(v) for a, m, v in filas}

    prestamos = por_mes(Prestamo.fecha_desembolso, Prestamo.monto, Prestamo.estado.in_(("VIGENTE", "CANCELADO")),
                        *en_sede(usuario, Prestamo.sucursal_id)) \
        if usuario.tiene_permiso("prestamos.ver") else None
    empenos = por_mes(Empeno.fecha, Empeno.capital_inicial, Empeno.estado != "ANULADO",
                      *en_sede(usuario, Empeno.sucursal_id)) \
        if usuario.tiene_permiso("empenos.ver") else None
    return [
        {"anio": a, "mes": m, "nombre": MESES[m - 1],
         "prestamos": prestamos.get((a, m), 0) if prestamos is not None else None,
         "empenos": empenos.get((a, m), 0) if empenos is not None else None}
        for a, m in lista
    ]
