"""Proceso de tareas programadas (contenedor `worker`).

Una vez al día, a partir de la hora configurada (`recordatorio_hora_envio`):
1. Actualiza estados de empeños (vencidos, remates → inventario).
2. Genera los recordatorios de WhatsApp del día.
3. Si el modo es API, los envía.
Cada 15 minutos reintenta los envíos fallidos, consulta en SUNAT las bajas de comprobantes en proceso y revisa si
ya es hora. Uso: python -m app.tareas
"""

import logging
import time as reloj

from sqlalchemy import func, select

from app.core.database import SessionLocal
from app.core.tiempo import ahora
from app.models import CuotaPrestamo, Prestamo
from app.services import eventos, facturacion, notificaciones, parametros
from app.services.empenos import sincronizar_estados

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("tareas")
INTERVALO_SEGUNDOS = 15 * 60


def ciclo(ultimo_dia):
    hoy = ahora().date()
    with SessionLocal() as db:
        hora = int(parametros.valor(db, "recordatorio_hora_envio", "9"))
        if ultimo_dia != hoy and ahora().hour >= hora:
            cambios = sincronizar_estados(db)
            creadas = notificaciones.generar(db)
            log.info("Estados actualizados: %s · recordatorios nuevos: %s", cambios, creadas)
            avisar_atrasados(db, hoy)
            ultimo_dia = hoy
        envio = notificaciones.enviar_pendientes(db)
        if envio["enviados"] or envio["errores"]:
            log.info("WhatsApp API: %s enviados, %s con error", envio["enviados"], envio["errores"])
        bajas = facturacion.revisar_bajas_pendientes(db)
        if bajas:
            log.info("SUNAT: %s bajas de comprobantes resueltas", bajas)
    return ultimo_dia


def avisar_atrasados(db, hoy) -> None:
    """Aviso del día a quienes cobran préstamos: cuántos tienen cuotas vencidas."""
    atrasados = db.scalar(select(func.count(func.distinct(CuotaPrestamo.prestamo_id))).join(Prestamo).where(
        Prestamo.estado == "VIGENTE", CuotaPrestamo.estado != "PAGADA", CuotaPrestamo.fecha_vencimiento < hoy)) or 0
    if atrasados:
        eventos.publicar({"tipo": "aviso", "titulo": "Préstamos con cuotas vencidas",
                          "mensaje": f"{atrasados} préstamo{'s' if atrasados != 1 else ''} con cuotas sin pagar",
                          "nivel": "alerta", "enlace": "/prestamos?filtro=ATRASADOS",
                          "destino": {"permiso": "prestamos.pagar"}})


def main():
    log.info("Proceso de tareas iniciado")
    ultimo_dia = None
    while True:
        try:
            ultimo_dia = ciclo(ultimo_dia)
        except Exception:  # noqa: BLE001 - el proceso no debe morir por un error puntual (BD reiniciándose, etc.)
            log.exception("Error en el ciclo de tareas")
        reloj.sleep(INTERVALO_SEGUNDOS)


if __name__ == "__main__":
    main()
