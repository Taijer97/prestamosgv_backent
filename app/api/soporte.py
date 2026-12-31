"""Tickets de soporte.

- Cualquier usuario conectado crea tickets y ve solo los suyos; puede responder y cerrarlos.
- Quien tiene `desarrollador.gestionar` ve todos, cambia estado y prioridad y responde como soporte.
- Hasta 3 imágenes (JPG, PNG o WEBP, 2 MB c/u) por ticket o respuesta. Se sirven solo a quien puede ver el ticket.
"""

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import usuario_actual
from app.core.tiempo import ahora
from app.models import TicketAdjunto, TicketRespuesta, TicketSoporte, Usuario
from app.models.soporte import ESTADOS
from app.schemas.comun import Esquema, Pagina, Ref, paginar
from app.services import archivos
from app.services.auditoria import registrar
from app.services.eventos import aviso
from app.services.desarrollo import PERMISO

router = APIRouter(prefix="/soporte", tags=["Soporte"])

SUBCARPETA = "soporte"
MAX_ADJUNTOS = 3
MAX_MB = 2
Categoria = Literal["ERROR", "MEJORA", "CONSULTA", "OTRO"]
Prioridad = Literal["BAJA", "MEDIA", "ALTA", "URGENTE"]
Estado = Literal["ABIERTO", "EN_PROGRESO", "RESUELTO", "CERRADO"]
NOMBRE_ESTADO = {"ABIERTO": "Abierto", "EN_PROGRESO": "En progreso", "RESUELTO": "Resuelto", "CERRADO": "Cerrado"}


class Persona(Esquema):
    id: int
    nombre_completo: str


class Adjunto(Esquema):
    id: int
    archivo: str


class RespuestaOut(Esquema):
    id: int
    mensaje: str
    de_soporte: bool
    creado_en: datetime
    usuario: Persona
    adjuntos: list[Adjunto]


class TicketResumen(Esquema):
    id: int
    titulo: str
    categoria: str
    prioridad: str
    estado: str
    creado_en: datetime
    actualizado_en: datetime
    usuario: Persona
    respuestas_total: int = 0


class TicketOut(TicketResumen):
    descripcion: str
    pagina: str | None
    cerrado_en: datetime | None
    sucursal: Ref | None = None
    adjuntos: list[Adjunto]
    respuestas: list[RespuestaOut]


class CambioIn(BaseModel):
    estado: Estado | None = None
    prioridad: Prioridad | None = None


def _es_soporte(u: Usuario) -> bool:
    return u.tiene_permiso(PERMISO)


def _ticket(db: Session, ticket_id: int, u: Usuario) -> TicketSoporte:
    t = db.get(TicketSoporte, ticket_id)
    # A quien no es soporte, un ticket ajeno «no existe» (no se revela que hay otros)
    if t is None or (t.usuario_id != u.id and not _es_soporte(u)):
        raise HTTPException(404, "Ticket no encontrado")
    return t


def _texto(valor: str, campo: str, minimo: int, maximo: int) -> str:
    valor = (valor or "").strip()
    if not minimo <= len(valor) <= maximo:
        raise HTTPException(422, f"{campo}: entre {minimo} y {maximo} caracteres")
    return valor


async def _adjuntar(db: Session, ticket: TicketSoporte, imagenes: list[UploadFile], respuesta_id: int | None = None):
    imagenes = [i for i in imagenes if i.filename]
    if len(imagenes) > MAX_ADJUNTOS:
        raise HTTPException(400, f"Máximo {MAX_ADJUNTOS} imágenes")
    guardadas: list[str] = []
    try:
        for imagen in imagenes:
            guardadas.append(await archivos.guardar_imagen(imagen, SUBCARPETA, MAX_MB))
    except HTTPException:
        for nombre in guardadas:
            archivos.eliminar(SUBCARPETA, nombre)
        raise
    for nombre in guardadas:
        db.add(TicketAdjunto(ticket_id=ticket.id, respuesta_id=respuesta_id, archivo=nombre))


def _salida(db: Session, t: TicketSoporte) -> TicketOut:
    db.refresh(t)
    out = TicketOut.model_validate(t)
    out.respuestas_total = len(t.respuestas)
    return out


@router.get("/tickets", response_model=Pagina[TicketResumen])
def listar(
    estado: Estado | None = None,
    abiertos: bool = False,
    mios: bool = False,
    q: str | None = Query(None, max_length=100),
    pagina: int = Query(1, ge=1),
    tamano: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    u: Usuario = Depends(usuario_actual),
):
    consulta = select(TicketSoporte)
    if mios or not _es_soporte(u):
        consulta = consulta.where(TicketSoporte.usuario_id == u.id)
    if estado:
        consulta = consulta.where(TicketSoporte.estado == estado)
    elif abiertos:
        consulta = consulta.where(TicketSoporte.estado.in_(("ABIERTO", "EN_PROGRESO")))
    if q and q.strip():
        filtro = f"%{q.strip()}%"
        condiciones = [TicketSoporte.titulo.ilike(filtro), TicketSoporte.descripcion.ilike(filtro)]
        if q.strip().lstrip("#").isdigit():
            condiciones.append(TicketSoporte.id == int(q.strip().lstrip("#")))
        consulta = consulta.where(or_(*condiciones))
    consulta = consulta.order_by(TicketSoporte.actualizado_en.desc(), TicketSoporte.id.desc())
    items, total = paginar(db, consulta, pagina, tamano)
    conteo = dict(db.execute(select(TicketRespuesta.ticket_id, func.count()).where(
        TicketRespuesta.ticket_id.in_([t.id for t in items])).group_by(TicketRespuesta.ticket_id)).all()) if items else {}
    salida = []
    for t in items:
        r = TicketResumen.model_validate(t)
        r.respuestas_total = conteo.get(t.id, 0)
        salida.append(r)
    return Pagina(items=salida, total=total, pagina=pagina, tamano=tamano)


@router.get("/resumen")
def resumen(db: Session = Depends(get_db), u: Usuario = Depends(usuario_actual)):
    """Tickets por estado (todos si es soporte; si no, los propios)."""
    consulta = select(TicketSoporte.estado, func.count()).group_by(TicketSoporte.estado)
    if not _es_soporte(u):
        consulta = consulta.where(TicketSoporte.usuario_id == u.id)
    conteo = dict(db.execute(consulta).all())
    return {e: conteo.get(e, 0) for e in ESTADOS}


@router.post("/tickets", response_model=TicketOut, status_code=201)
async def crear(
    request: Request,
    titulo: str = Form(...),
    descripcion: str = Form(...),
    categoria: Categoria = Form("ERROR"),
    prioridad: Prioridad = Form("MEDIA"),
    pagina: str | None = Form(None),
    imagenes: list[UploadFile] = File(default_factory=list),
    db: Session = Depends(get_db),
    u: Usuario = Depends(usuario_actual),
):
    t = TicketSoporte(
        usuario_id=u.id, sucursal_id=u.sucursal_id, titulo=_texto(titulo, "Título", 5, 150),
        descripcion=_texto(descripcion, "Descripción", 10, 5000), categoria=categoria, prioridad=prioridad,
        pagina=(pagina or "").strip()[:200] or None, estado="ABIERTO",
    )
    db.add(t)
    db.flush()
    await _adjuntar(db, t, imagenes)
    registrar(db, request=request, usuario=u, accion="CREAR", entidad="tickets_soporte", entidad_id=t.id,
              descripcion=t.titulo)
    aviso(db, f"Nuevo ticket #{t.id}", f"{u.nombre_completo}: {t.titulo}", nivel="alerta" if prioridad in ("ALTA", "URGENTE") else "info",
          enlace=f"/desarrollador?seccion=tickets&ticket={t.id}", permiso=PERMISO, excluir_usuario=u.id)
    db.commit()
    return _salida(db, t)


@router.get("/tickets/{ticket_id}", response_model=TicketOut)
def obtener(ticket_id: int, db: Session = Depends(get_db), u: Usuario = Depends(usuario_actual)):
    return _salida(db, _ticket(db, ticket_id, u))


@router.post("/tickets/{ticket_id}/respuestas", response_model=TicketOut, status_code=201)
async def responder(
    ticket_id: int,
    mensaje: str = Form(...),
    imagenes: list[UploadFile] = File(default_factory=list),
    db: Session = Depends(get_db),
    u: Usuario = Depends(usuario_actual),
):
    t = _ticket(db, ticket_id, u)
    if t.estado == "CERRADO":
        raise HTTPException(400, "El ticket está cerrado. Cree uno nuevo si el problema continúa.")
    soporte = _es_soporte(u) and t.usuario_id != u.id
    r = TicketRespuesta(ticket_id=t.id, usuario_id=u.id, mensaje=_texto(mensaje, "Mensaje", 1, 5000), de_soporte=soporte)
    db.add(r)
    db.flush()
    await _adjuntar(db, t, imagenes, r.id)
    if soporte:
        if t.estado == "ABIERTO":
            t.estado = "EN_PROGRESO"
        aviso(db, f"Respuesta en su ticket #{t.id}", t.titulo, enlace=f"/soporte?ticket={t.id}", usuario_id=t.usuario_id)
    else:
        if t.estado == "RESUELTO":  # el usuario responde: el problema sigue
            t.estado, t.cerrado_en = "ABIERTO", None
        aviso(db, f"Ticket #{t.id}: nueva respuesta", f"{u.nombre_completo}: {t.titulo}",
              enlace=f"/desarrollador?seccion=tickets&ticket={t.id}", permiso=PERMISO, excluir_usuario=u.id)
    t.actualizado_en = ahora()
    db.commit()
    return _salida(db, t)


@router.patch("/tickets/{ticket_id}", response_model=TicketOut)
def cambiar(ticket_id: int, datos: CambioIn, request: Request, db: Session = Depends(get_db),
            u: Usuario = Depends(usuario_actual)):
    t = _ticket(db, ticket_id, u)
    if not _es_soporte(u):
        # El autor solo puede cerrar su propio ticket
        if datos.prioridad or datos.estado not in (None, "CERRADO"):
            raise HTTPException(403, "Solo soporte cambia el estado y la prioridad")
    antes = {"estado": t.estado, "prioridad": t.prioridad}
    if datos.prioridad:
        t.prioridad = datos.prioridad
    if datos.estado and datos.estado != t.estado:
        t.estado = datos.estado
        t.cerrado_en = ahora() if datos.estado in ("RESUELTO", "CERRADO") else None
        if t.usuario_id != u.id:
            aviso(db, f"Ticket #{t.id}: {NOMBRE_ESTADO[t.estado]}", t.titulo, nivel="exito" if t.estado == "RESUELTO" else "info",
                  enlace=f"/soporte?ticket={t.id}", usuario_id=t.usuario_id)
    despues = {"estado": t.estado, "prioridad": t.prioridad}
    if antes != despues:
        registrar(db, request=request, usuario=u, accion="EDITAR", entidad="tickets_soporte", entidad_id=t.id,
                  antes=antes, despues=despues)
    db.commit()
    return _salida(db, t)


@router.get("/archivos/{nombre}")
def ver_archivo(nombre: str, db: Session = Depends(get_db), u: Usuario = Depends(usuario_actual)):
    adjunto = db.scalar(select(TicketAdjunto).where(TicketAdjunto.archivo == nombre))
    if adjunto is None:
        raise HTTPException(404, "Archivo no encontrado")
    _ticket(db, adjunto.ticket_id, u)
    return FileResponse(archivos.ruta_segura(SUBCARPETA, nombre), headers={"Cache-Control": "private, max-age=3600"})
