from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import requiere, usuario_actual
from app.models import Empresa, Parametro, Usuario
from app.schemas.empresa import EmpresaIn, EmpresaOut, ParametroOut
from app.services.auditoria import diferencias, registrar, snapshot

router = APIRouter(prefix="/configuracion", tags=["Configuración"])


def _empresa(db: Session) -> Empresa:
    e = db.get(Empresa, 1)
    if e is None:
        raise HTTPException(500, "Datos de empresa no inicializados. Ejecute el seed.")
    return e


# Los datos de la empresa los necesita cualquier pantalla (cabeceras, tickets)
@router.get("/empresa", response_model=EmpresaOut)
def obtener_empresa(db: Session = Depends(get_db), _: Usuario = Depends(usuario_actual)):
    return _empresa(db)


@router.put("/empresa", response_model=EmpresaOut)
def actualizar_empresa(
    datos: EmpresaIn,
    request: Request,
    db: Session = Depends(get_db),
    actual: Usuario = Depends(requiere("configuracion.editar")),
):
    e = _empresa(db)
    antes = snapshot(e)
    for campo, valor in datos.model_dump().items():
        setattr(e, campo, valor)
    a, d = diferencias(antes, snapshot(e))
    registrar(db, request=request, usuario=actual, accion="EDITAR", entidad="empresa", entidad_id=1, antes=a, despues=d)
    db.commit()
    return e


@router.get("/parametros", response_model=list[ParametroOut])
def listar_parametros(db: Session = Depends(get_db), _: Usuario = Depends(usuario_actual)):
    return list(db.scalars(select(Parametro).order_by(Parametro.grupo, Parametro.clave)))


def _normalizar(param: Parametro, valor) -> str:
    texto = str(valor).strip()
    if param.tipo == "booleano":
        if texto.lower() not in {"true", "false"}:
            raise HTTPException(400, f"{param.descripcion}: debe ser verdadero o falso")
        return texto.lower()
    if param.tipo == "entero":
        if not texto.lstrip("-").isdigit():
            raise HTTPException(400, f"{param.descripcion}: debe ser un número entero")
        return str(int(texto))
    if param.tipo == "decimal":
        try:
            return str(Decimal(texto))
        except InvalidOperation:
            raise HTTPException(400, f"{param.descripcion}: debe ser un número") from None
    if param.opciones and texto not in param.opciones.split(","):
        raise HTTPException(400, f"{param.descripcion}: valor no permitido")
    if not texto:
        raise HTTPException(400, f"{param.descripcion}: no puede estar vacío")
    return texto[:2000]


@router.put("/parametros", response_model=list[ParametroOut])
def actualizar_parametros(
    request: Request,
    valores: dict[str, str | int | float | bool] = Body(...),
    db: Session = Depends(get_db),
    actual: Usuario = Depends(requiere("configuracion.editar")),
):
    params = {p.clave: p for p in db.scalars(select(Parametro).where(Parametro.clave.in_(valores.keys())))}
    desconocidos = set(valores) - set(params)
    if desconocidos:
        raise HTTPException(400, f"Parámetros desconocidos: {', '.join(sorted(desconocidos))}")
    antes, despues = {}, {}
    for clave, valor in valores.items():
        p = params[clave]
        nuevo = _normalizar(p, valor)
        if nuevo != p.valor:
            antes[clave], despues[clave] = p.valor, nuevo
            p.valor = nuevo
    if despues:
        registrar(db, request=request, usuario=actual, accion="EDITAR", entidad="parametros", antes=antes,
                  despues=despues)
    db.commit()
    return list(db.scalars(select(Parametro).order_by(Parametro.grupo, Parametro.clave)))
