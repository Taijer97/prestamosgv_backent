from datetime import date, datetime, time

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.sedes import en_sede, exigir_misma_sede
from app.core.deps import requiere
from app.core.tiempo import ahora
from app.models import Notificacion, Parametro, PlantillaMensaje, Usuario
from app.schemas.comun import Esquema, Pagina, TextoOpc, paginar
from app.schemas.empeno import ClienteMini
from app.services import notificaciones as svc
from app.services.auditoria import registrar
from app.services.empenos import sincronizar_estados
from app.services import parametros

router = APIRouter(prefix="/notificaciones", tags=["Recordatorios"])


class NotificacionOut(Esquema):
    id: int
    tipo: str
    entidad: str
    entidad_id: int
    cliente: ClienteMini
    telefono: str | None
    mensaje: str
    estado: str
    canal: str | None
    creado_en: datetime
    enviado_en: datetime | None
    intentos: int
    error: str | None
    enlace: str | None = None


class PlantillaOut(Esquema):
    tipo: str
    nombre: str
    texto: str
    activa: bool
    plantilla_meta: str | None
    idioma_meta: str


class PlantillaIn(BaseModel):
    texto: str = Field(min_length=10, max_length=1000)
    activa: bool = True
    plantilla_meta: TextoOpc = Field(default=None, max_length=80)
    idioma_meta: str = Field(default="es", max_length=10)


def _salida(n: Notificacion) -> NotificacionOut:
    out = NotificacionOut.model_validate(n)
    out.enlace = svc.enlace_whatsapp(n)
    return out


def _obtener(db: Session, usuario: Usuario, notificacion_id: int) -> Notificacion:
    n = db.get(Notificacion, notificacion_id)
    if n is None:
        raise HTTPException(404, "Recordatorio no encontrado")
    exigir_misma_sede(db, usuario, n.sucursal_id, "Este recordatorio")
    return n


@router.get("/estado")
def estado(db: Session = Depends(get_db), actual: Usuario = Depends(requiere("notificaciones.ver"))):
    def param(c, d):
        return parametros.valor(db, c, d)

    pendientes = db.scalar(select(func.count()).select_from(Notificacion).where(
        Notificacion.estado == "PENDIENTE", *en_sede(actual, Notificacion.sucursal_id))) or 0
    return {"activo": param("whatsapp_activo", "false") == "true", "modo": param("whatsapp_modo", "ENLACE"),
            "api_configurada": svc.api_configurada(), "pendientes": pendientes}


@router.get("", response_model=Pagina[NotificacionOut])
def listar(
    estado: str | None = None, tipo: str | None = None, desde: date | None = None, hasta: date | None = None,
    pagina: int = Query(1, ge=1), tamano: int = Query(30, ge=1, le=100),
    db: Session = Depends(get_db), actual: Usuario = Depends(requiere("notificaciones.ver")),
):
    consulta = (select(Notificacion).where(*en_sede(actual, Notificacion.sucursal_id))
                .order_by(Notificacion.creado_en.desc(), Notificacion.id.desc()))
    if estado:
        consulta = consulta.where(Notificacion.estado == estado)
    if tipo:
        consulta = consulta.where(Notificacion.tipo == tipo)
    if desde:
        consulta = consulta.where(Notificacion.creado_en >= datetime.combine(desde, time.min))
    if hasta:
        consulta = consulta.where(Notificacion.creado_en <= datetime.combine(hasta, time.max))
    items, total = paginar(db, consulta, pagina, tamano)
    return Pagina(items=[_salida(n) for n in items], total=total, pagina=pagina, tamano=tamano)


@router.post("/generar")
def generar(request: Request, db: Session = Depends(get_db), actual: Usuario = Depends(requiere("notificaciones.enviar"))):
    sincronizar_estados(db)
    creadas = svc.generar(db)
    envio = svc.enviar_pendientes(db)
    registrar(db, request=request, usuario=actual, accion="GENERAR", entidad="notificaciones",
              descripcion=f"{creadas} recordatorios nuevos; enviados por API: {envio['enviados']}")
    db.commit()
    return {"creadas": creadas, **envio}


@router.post("/enviar-pendientes")
def enviar_pendientes(db: Session = Depends(get_db), actual: Usuario = Depends(requiere("notificaciones.enviar"))):
    return svc.enviar_pendientes(db)


@router.post("/{notificacion_id}/marcar-enviado", response_model=NotificacionOut)
def marcar_enviado(notificacion_id: int, db: Session = Depends(get_db),
                   actual: Usuario = Depends(requiere("notificaciones.enviar"))):
    """En modo ENLACE: el usuario abrió WhatsApp y envió el mensaje."""
    n = _obtener(db, actual, notificacion_id)
    n.estado = "ENVIADO"
    n.canal = "ENLACE"
    n.enviado_en = ahora()
    n.enviado_por_id = actual.id
    n.error = None
    db.commit()
    return _salida(n)


@router.post("/{notificacion_id}/omitir", response_model=NotificacionOut)
def omitir(notificacion_id: int, db: Session = Depends(get_db),
           actual: Usuario = Depends(requiere("notificaciones.enviar"))):
    n = _obtener(db, actual, notificacion_id)
    if n.estado == "ENVIADO":
        raise HTTPException(409, "El recordatorio ya fue enviado")
    n.estado = "OMITIDO"
    db.commit()
    return _salida(n)


@router.get("/plantillas", response_model=list[PlantillaOut])
def plantillas(db: Session = Depends(get_db), actual: Usuario = Depends(requiere("notificaciones.ver"))):
    return list(db.scalars(select(PlantillaMensaje).order_by(PlantillaMensaje.tipo)))


@router.put("/plantillas/{tipo}", response_model=PlantillaOut)
def editar_plantilla(tipo: str, datos: PlantillaIn, request: Request, db: Session = Depends(get_db),
                     actual: Usuario = Depends(requiere("notificaciones.editar"))):
    p = db.get(PlantillaMensaje, tipo)
    if p is None:
        raise HTTPException(404, "Plantilla no encontrada")
    prueba = {"cliente": "x", "codigo": "x", "fecha": "x", "monto": "x", "empresa": "x", "telefono": "x"}
    try:
        datos.texto.format(**prueba)
    except (KeyError, IndexError, ValueError):
        raise HTTPException(400, "El texto usa una variable desconocida. Use {cliente}, {codigo}, {fecha}, "
                                 "{monto}, {empresa} o {telefono}") from None
    for campo, valor in datos.model_dump().items():
        setattr(p, campo, valor)
    registrar(db, request=request, usuario=actual, accion="EDITAR", entidad="plantillas_mensaje", entidad_id=tipo)
    db.commit()
    return p
