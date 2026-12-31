from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.core.database import Base, get_db
from app.core.deps import requiere
from app.core.security import hash_password
from app.models import Bitacora, Rol, Sucursal, Usuario, usuario_sucursales
from app.schemas.comun import Mensaje, Pagina, paginar
from app.core.pin import pin_debil
from app.schemas.seguridad import ResetPinIn, UsuarioCreate, UsuarioOut, UsuarioUpdate
from app.services.auditoria import diferencias, registrar, snapshot

router = APIRouter(prefix="/usuarios", tags=["Usuarios"])


def _obtener(db: Session, usuario_id: int) -> Usuario:
    u = db.get(Usuario, usuario_id)
    if u is None:
        raise HTTPException(404, "Usuario no encontrado")
    return u


def _validar_refs(db: Session, rol_id: int, sucursal_id: int | None) -> Rol:
    rol = db.get(Rol, rol_id)
    if rol is None or not rol.activo:
        raise HTTPException(400, "El rol seleccionado no existe o está inactivo")
    if sucursal_id is not None:
        suc = db.get(Sucursal, sucursal_id)
        if suc is None or not suc.activa:
            raise HTTPException(400, "La sucursal seleccionada no existe o está inactiva")
    return rol


def _proteger_desarrollador(actual: Usuario, *roles: Rol) -> None:
    """Solo un desarrollador asigna el rol Desarrollador o administra a quien lo tiene."""
    if any(r.es_desarrollador for r in roles) and not actual.es_desarrollador:
        raise HTTPException(403, "Solo un desarrollador puede asignar el rol Desarrollador o modificar a sus usuarios")


def _otros_desarrolladores_activos(db: Session, excepto_id: int) -> int:
    return db.scalar(
        select(func.count()).select_from(Usuario).join(Rol)
        .where(Rol.es_desarrollador.is_(True), Usuario.activo.is_(True), Usuario.id != excepto_id)
    ) or 0


def _ids(u: Usuario) -> list[int]:
    return sorted(s.id for s in u.sedes)


def _sedes(db: Session, principal_id: int | None, sede_ids: list[int]) -> list[Sucursal]:
    """Sedes donde puede trabajar: la principal más las adicionales (todas activas)."""
    ids = set(sede_ids) | ({principal_id} if principal_id else set())
    if ids and principal_id is None:
        raise HTTPException(400, "Elija la sede principal del usuario")
    sedes = list(db.scalars(select(Sucursal).where(Sucursal.id.in_(ids), Sucursal.activa.is_(True)))) if ids else []
    if len(sedes) != len(ids):
        raise HTTPException(400, "Alguna de las sedes elegidas no existe o está inactiva")
    return sorted(sedes, key=lambda x: x.id)


def _otros_admins_activos(db: Session, excepto_id: int) -> int:
    return db.scalar(
        select(func.count())
        .select_from(Usuario)
        .join(Rol)
        .where(Rol.es_sistema.is_(True), Usuario.activo.is_(True), Usuario.id != excepto_id)
    ) or 0


def _validar_dni(db: Session, dni: str, propio_id: int | None = None) -> None:
    otro = db.scalar(select(Usuario).where(Usuario.dni == dni))
    if otro is not None and otro.id != propio_id:
        raise HTTPException(409, f"El DNI ya está asignado al usuario {otro.username}")


def _validar_pin(pin: str, dni: str | None) -> None:
    motivo = pin_debil(pin, dni)
    if motivo:
        raise HTTPException(400, motivo)


@router.get("", response_model=Pagina[UsuarioOut])
def listar(
    q: str | None = None,
    activo: bool | None = None,
    pagina: int = Query(1, ge=1),
    tamano: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    _: Usuario = Depends(requiere("usuarios.ver")),
):
    consulta = select(Usuario).order_by(Usuario.nombre_completo)
    if q:
        patron = f"%{q.strip()}%"
        consulta = consulta.where(or_(Usuario.username.ilike(patron), Usuario.nombre_completo.ilike(patron),
                                     Usuario.dni.ilike(patron)))
    if activo is not None:
        consulta = consulta.where(Usuario.activo.is_(activo))
    items, total = paginar(db, consulta, pagina, tamano)
    return Pagina(items=items, total=total, pagina=pagina, tamano=tamano)


@router.get("/{usuario_id}", response_model=UsuarioOut)
def obtener(usuario_id: int, db: Session = Depends(get_db), _: Usuario = Depends(requiere("usuarios.ver"))):
    return _obtener(db, usuario_id)


@router.post("", response_model=UsuarioOut, status_code=201)
def crear(
    datos: UsuarioCreate,
    request: Request,
    db: Session = Depends(get_db),
    actual: Usuario = Depends(requiere("usuarios.crear")),
):
    username = datos.username.lower()
    if db.scalar(select(Usuario).where(Usuario.username == username)):
        raise HTTPException(409, "El nombre de usuario ya existe")
    _validar_dni(db, datos.dni)
    _validar_pin(datos.pin, datos.dni)
    _proteger_desarrollador(actual, _validar_refs(db, datos.rol_id, datos.sucursal_id))
    sedes = _sedes(db, datos.sucursal_id, datos.sede_ids)
    u = Usuario(
        username=username,
        dni=datos.dni,
        nombre_completo=datos.nombre_completo.strip(),
        email=datos.email,
        telefono=datos.telefono,
        rol_id=datos.rol_id,
        sucursal_id=datos.sucursal_id,
        sedes=sedes,
        password_hash=hash_password(datos.pin),
        debe_cambiar_password=True,
    )
    db.add(u)
    db.flush()
    registrar(db, request=request, usuario=actual, accion="CREAR", entidad="usuarios", entidad_id=u.id,
              descripcion=f"Usuario {u.username}", despues={**snapshot(u), "sedes": _ids(u)})
    db.commit()
    db.refresh(u)
    return u


@router.put("/{usuario_id}", response_model=UsuarioOut)
def actualizar(
    usuario_id: int,
    datos: UsuarioUpdate,
    request: Request,
    db: Session = Depends(get_db),
    actual: Usuario = Depends(requiere("usuarios.editar")),
):
    u = _obtener(db, usuario_id)
    nuevo_rol = _validar_refs(db, datos.rol_id, datos.sucursal_id)
    _proteger_desarrollador(actual, u.rol, nuevo_rol)
    if u.id == actual.id and not datos.activo:
        raise HTTPException(400, "No puede desactivar su propio usuario")
    pierde_admin = u.es_admin and u.activo and (not nuevo_rol.es_sistema or not datos.activo)
    if pierde_admin and _otros_admins_activos(db, u.id) == 0:
        raise HTTPException(400, "Debe existir al menos un administrador activo")
    pierde_dev = u.es_desarrollador and u.activo and (not nuevo_rol.es_desarrollador or not datos.activo)
    if pierde_dev and _otros_desarrolladores_activos(db, u.id) == 0:
        raise HTTPException(400, "Debe existir al menos un desarrollador activo")

    _validar_dni(db, datos.dni, u.id)
    sedes = _sedes(db, datos.sucursal_id, datos.sede_ids)
    antes = {**snapshot(u), "sedes": _ids(u)}
    if u.dni != datos.dni:
        u.token_version += 1  # cambió su credencial de ingreso: cierra sus sesiones
    u.dni = datos.dni
    u.nombre_completo = datos.nombre_completo.strip()
    u.email = datos.email
    u.telefono = datos.telefono
    u.rol_id = datos.rol_id
    u.sucursal_id = datos.sucursal_id
    u.sedes = sedes
    if u.activo and not datos.activo:
        u.token_version += 1  # cierra sus sesiones abiertas
    u.activo = datos.activo
    db.flush()
    db.refresh(u)
    a, d = diferencias(antes, {**snapshot(u), "sedes": _ids(u)})
    registrar(db, request=request, usuario=actual, accion="EDITAR", entidad="usuarios", entidad_id=u.id,
              descripcion=f"Usuario {u.username}", antes=a, despues=d)
    db.commit()
    return u


@router.post("/{usuario_id}/pin", response_model=Mensaje)
def restablecer_pin(
    usuario_id: int,
    datos: ResetPinIn,
    request: Request,
    db: Session = Depends(get_db),
    actual: Usuario = Depends(requiere("usuarios.editar")),
):
    u = _obtener(db, usuario_id)
    _proteger_desarrollador(actual, u.rol)
    if not u.dni:
        raise HTTPException(400, "Asigne primero el DNI del usuario")
    _validar_pin(datos.pin, u.dni)
    u.password_hash = hash_password(datos.pin)
    u.debe_cambiar_password = True
    u.token_version += 1
    u.intentos_fallidos = 0
    u.bloqueado_hasta = None
    registrar(db, request=request, usuario=actual, accion="RESET_PIN", entidad="usuarios", entidad_id=u.id,
              descripcion=f"Usuario {u.username}")
    db.commit()
    return Mensaje(mensaje="PIN restablecido. El usuario deberá cambiarlo al ingresar.")


@router.post("/{usuario_id}/desbloquear", response_model=Mensaje)
def desbloquear(
    usuario_id: int,
    request: Request,
    db: Session = Depends(get_db),
    actual: Usuario = Depends(requiere("usuarios.editar")),
):
    u = _obtener(db, usuario_id)
    _proteger_desarrollador(actual, u.rol)
    u.intentos_fallidos = 0
    u.bloqueado_hasta = None
    registrar(db, request=request, usuario=actual, accion="DESBLOQUEAR", entidad="usuarios", entidad_id=u.id,
              descripcion=f"Usuario {u.username}")
    db.commit()
    return Mensaje(mensaje="Usuario desbloqueado")


@router.delete("/{usuario_id}", response_model=Mensaje)
def desactivar(
    usuario_id: int,
    request: Request,
    db: Session = Depends(get_db),
    actual: Usuario = Depends(requiere("usuarios.eliminar")),
):
    u = _obtener(db, usuario_id)
    _proteger_desarrollador(actual, u.rol)
    if u.id == actual.id:
        raise HTTPException(400, "No puede desactivar su propio usuario")
    if u.es_admin and _otros_admins_activos(db, u.id) == 0:
        raise HTTPException(400, "Debe existir al menos un administrador activo")
    u.activo = False
    u.token_version += 1
    registrar(db, request=request, usuario=actual, accion="DESACTIVAR", entidad="usuarios", entidad_id=u.id,
              descripcion=f"Usuario {u.username}")
    db.commit()
    return Mensaje(mensaje="Usuario desactivado")


# Eventos de bitácora que no son operaciones: no impiden el borrado definitivo
ACCIONES_DE_SESION = ("LOGIN", "LOGOUT", "CAMBIO_PIN")


def _operaciones(db: Session, usuario_id: int) -> int:
    """Cuántos registros del sistema (fuera de sus sedes y sus ingresos) apuntan al usuario."""
    total = 0
    for tabla in Base.metadata.sorted_tables:
        if tabla.name == usuario_sucursales.name:
            continue
        for fk in tabla.foreign_keys:
            if fk.column.table.name != "usuarios":
                continue
            consulta = select(func.count()).select_from(tabla).where(fk.parent == usuario_id)
            if tabla.name == Bitacora.__tablename__:
                consulta = consulta.where(Bitacora.accion.not_in(ACCIONES_DE_SESION))
            total += db.scalar(consulta) or 0
    return total


@router.delete("/{usuario_id}/definitivo", response_model=Mensaje)
def eliminar_definitivo(
    usuario_id: int,
    request: Request,
    db: Session = Depends(get_db),
    actual: Usuario = Depends(requiere("usuarios.eliminar")),
):
    """Borra un usuario para siempre. Solo el desarrollador, y solo si el usuario no registró operaciones."""
    if not actual.es_desarrollador:
        raise HTTPException(403, "Solo un desarrollador puede eliminar usuarios definitivamente")
    u = _obtener(db, usuario_id)
    if u.id == actual.id:
        raise HTTPException(400, "No puede eliminar su propio usuario")
    if u.activo and u.es_admin and _otros_admins_activos(db, u.id) == 0:
        raise HTTPException(400, "Debe existir al menos un administrador activo")
    if u.activo and u.es_desarrollador and _otros_desarrolladores_activos(db, u.id) == 0:
        raise HTTPException(400, "Debe existir al menos un desarrollador activo")
    if _operaciones(db, u.id):
        raise HTTPException(
            409, f"{u.username} tiene operaciones registradas y no se puede eliminar; desactívelo en su lugar")

    datos = {**snapshot(u), "sedes": _ids(u), "rol": u.rol.nombre}
    # Sus ingresos y salidas quedan en la bitácora, pero sin el vínculo al usuario borrado
    db.execute(update(Bitacora).where(Bitacora.usuario_id == u.id).values(usuario_id=None))
    u.sedes = []
    db.delete(u)
    db.flush()
    registrar(db, request=request, usuario=actual, accion="ELIMINAR", entidad="usuarios", entidad_id=usuario_id,
              descripcion=f"Usuario {datos.get('username')} eliminado definitivamente", antes=datos)
    db.commit()
    return Mensaje(mensaje="Usuario eliminado definitivamente")
