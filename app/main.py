from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import (
    auditoria,
    auth,
    autorizaciones,
    caja,
    comprobantes,
    compras,
    categorias,
    clientes,
    configuracion,
    dashboard,
    desarrollo,
    empenos,
    gastos,
    inventario,
    notificaciones,
    prestamos,
    productos_prestamo,
    reportes,
    roles,
    soporte,
    sucursales,
    tiempo_real,
    usuarios,
    ventas,
)
from app.core.config import settings
from app.core.limite import LimiteConcurrencia
from app.services.tiempo_real import hub


@asynccontextmanager
async def ciclo_de_vida(_app: FastAPI):
    await hub.iniciar()  # escucha el canal de eventos de Redis (si está configurado)
    yield
    await hub.detener()


app = FastAPI(
    title=settings.APP_NAME,
    version="0.1.0",
    docs_url="/api/docs",
    redoc_url=None,
    openapi_url="/api/openapi.json",
    lifespan=ciclo_de_vida,
)

# Primero el límite y luego CORS: así el 503 de "servidor ocupado" también lleva cabeceras CORS
app.add_middleware(LimiteConcurrencia, maximo=settings.MAX_PETICIONES_SIMULTANEAS,
                   espera_maxima=settings.ESPERA_MAXIMA_COLA, excluir=("/api/health",))
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

PREFIJO = "/api/v1"
for modulo in (auth, usuarios, roles, sucursales, configuracion, clientes, auditoria, dashboard, categorias,
               caja, empenos, productos_prestamo, prestamos, inventario, ventas, compras, gastos,
               notificaciones, comprobantes, reportes, autorizaciones, tiempo_real, desarrollo, soporte):
    app.include_router(modulo.router, prefix=PREFIJO)


@app.get("/api/health", tags=["Sistema"])
def health():
    return {"estado": "ok", "app": settings.APP_NAME}
