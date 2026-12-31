from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.deps import usuario_actual
from app.core.sedes import sedes_disponibles
from app.core.security import crear_token, hash_password, verificar_password
from app.core.tiempo import ahora
from app.models import Usuario
from app.schemas.comun import Mensaje, Ref
from app.core.pin import pin_debil
from app.schemas.seguridad import CambiarPinIn, LoginIn, SucursalSesion, TokenOut, UsuarioSesion
from app.services import acceso, almacen
from app.services.auditoria import registrar

router = APIRouter(prefix="/auth", tags=["Autenticación"])


def _sede(s) -> SucursalSesion:
    return SucursalSesion(id=s.id, nombre=s.nombre, exonerada_igv=bool(s.exonerada_igv))


def sesion(db: Session, u: Usuario) -> UsuarioSesion:
    return UsuarioSesion(
        id=u.id,
        username=u.username,
        nombre_completo=u.nombre_completo,
        rol=Ref(id=u.rol.id, nombre=u.rol.nombre),
        sucursal=_sede(u.sucursal) if u.sucursal else None,
        sedes=[_sede(s) for s in sedes_disponibles(db, u)],
        todas_las_sedes=u.puede_todas_las_sedes(),
        es_admin=u.es_admin,
        es_desarrollador=u.es_desarrollador,
        debe_cambiar_password=u.debe_cambiar_password,
        tutorial_pendiente=u.tutorial_visto_en is None,
        permisos=sorted(u.codigos_permiso()),
    )


def _ip(request: Request) -> str:
    reenviada = request.headers.get("x-forwarded-for")
    return reenviada.split(",")[0].strip() if reenviada else (request.client.host if request.client else "?")


@router.post("/login", response_model=TokenOut)
def login(datos: LoginIn, request: Request, db: Session = Depends(get_db)):
    """Ingreso con DNI y PIN de 6 dígitos. Tras 3 intentos fallidos la cuenta se bloquea por unos minutos."""
    # Límite por IP (en Redis, compartido entre procesos): frena el probar PIN con muchos DNI distintos
    clave_ip = f"login:ip:{_ip(request)}"
    if int(almacen.obtener(clave_ip) or 0) >= settings.MAX_FALLOS_LOGIN_IP:
        raise HTTPException(429, "Demasiados intentos fallidos desde este equipo. Espere unos minutos.")
    try:
        usuario = acceso.autenticar(db, request, datos.dni, datos.pin)
    except HTTPException:
        almacen.incrementar(clave_ip, settings.MINUTOS_VENTANA_LOGIN_IP * 60)
        raise

    if not usuario.activo:
        db.commit()
        raise HTTPException(403, "Usuario desactivado. Comuníquese con el administrador.")

    usuario.ultimo_acceso = ahora()
    registrar(db, request=request, usuario=usuario, accion="LOGIN", entidad="usuarios", entidad_id=usuario.id)
    db.commit()
    return TokenOut(access_token=crear_token(usuario.id, usuario.token_version), usuario=sesion(db, usuario))


@router.get("/me", response_model=UsuarioSesion)
def me(db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)):
    return sesion(db, usuario)


@router.post("/tutorial", response_model=UsuarioSesion)
def tutorial_visto(db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)):
    """Marca el tutorial de bienvenida como visto (terminado o saltado): no se vuelve a abrir solo."""
    if usuario.tutorial_visto_en is None:
        usuario.tutorial_visto_en = ahora()
        db.commit()
    return sesion(db, usuario)


@router.post("/cambiar-pin", response_model=TokenOut)
def cambiar_pin(
    datos: CambiarPinIn,
    request: Request,
    db: Session = Depends(get_db),
    usuario: Usuario = Depends(usuario_actual),
):
    if not verificar_password(datos.pin_actual, usuario.password_hash):
        raise HTTPException(400, "El PIN actual no es correcto")
    if datos.pin_actual == datos.pin_nuevo:
        raise HTTPException(400, "El nuevo PIN debe ser distinto al actual")
    motivo = pin_debil(datos.pin_nuevo, usuario.dni)
    if motivo:
        raise HTTPException(400, motivo)
    usuario.password_hash = hash_password(datos.pin_nuevo)
    usuario.debe_cambiar_password = False
    usuario.token_version += 1
    registrar(db, request=request, usuario=usuario, accion="CAMBIO_PIN", entidad="usuarios", entidad_id=usuario.id)
    db.commit()
    # Devuelve un token nuevo: los anteriores quedan invalidados
    return TokenOut(access_token=crear_token(usuario.id, usuario.token_version), usuario=sesion(db, usuario))


@router.post("/logout", response_model=Mensaje)
def logout(request: Request, db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)):
    registrar(db, request=request, usuario=usuario, accion="LOGOUT", entidad="usuarios", entidad_id=usuario.id)
    db.commit()
    return Mensaje(mensaje="Sesión cerrada")
