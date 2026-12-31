from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Literal

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import requiere, usuario_actual
from app.models import Empresa, Parametro, Usuario
from app.schemas.empresa import EmpresaIn, EmpresaOut, ParametroOut
from app.services import facturacion
from app.services.auditoria import diferencias, registrar, snapshot
from app.services.sunat import certificado as cert_svc
from app.services.sunat.cifrado import cifrar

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


# ------------------------------------------------------------------ emisión directa a SUNAT
class SunatOut(BaseModel):
    modo: str
    usuario_sol: str | None
    clave_sol_guardada: bool
    certificado_titular: str | None
    certificado_vence: datetime | None
    certificado_prueba: bool
    faltantes: list[str]
    listo: bool


class SunatIn(BaseModel):
    modo: Literal["BETA", "PRODUCCION"]
    usuario_sol: str | None = Field(default=None, max_length=30, pattern=r"^[A-Za-z0-9]*$")
    clave_sol: str | None = Field(default=None, max_length=60)  # vacía = conserva la guardada


def _sunat(db: Session) -> SunatOut:
    cfg = facturacion.configuracion(db)
    falta = facturacion.faltantes(db)
    return SunatOut(modo=cfg.modo, usuario_sol=cfg.usuario_sol, clave_sol_guardada=bool(cfg.clave_sol),
                    certificado_titular=cfg.certificado_titular, certificado_vence=cfg.certificado_vence,
                    certificado_prueba=cfg.certificado_prueba, faltantes=falta, listo=not falta)


@router.get("/sunat", response_model=SunatOut)
def obtener_sunat(db: Session = Depends(get_db), _: Usuario = Depends(requiere("configuracion.editar"))):
    return _sunat(db)


@router.put("/sunat", response_model=SunatOut)
def actualizar_sunat(datos: SunatIn, request: Request, db: Session = Depends(get_db),
                     actual: Usuario = Depends(requiere("configuracion.editar"))):
    cfg = facturacion.configuracion(db)
    antes = {"modo": cfg.modo, "usuario_sol": cfg.usuario_sol}
    cfg.modo = datos.modo
    cfg.usuario_sol = (datos.usuario_sol or "").upper() or None
    if datos.clave_sol:
        cfg.clave_sol = cifrar(datos.clave_sol)
    despues = {"modo": cfg.modo, "usuario_sol": cfg.usuario_sol}
    if datos.clave_sol:
        despues["clave_sol"] = "(cambiada)"
    registrar(db, request=request, usuario=actual, accion="EDITAR", entidad="configuracion_sunat", entidad_id=1,
              antes=antes, despues=despues)
    db.commit()
    return _sunat(db)


def _guardar_certificado(db: Session, pfx: bytes, clave: str, prueba: bool) -> cert_svc.Certificado:
    try:
        cert = cert_svc.cargar(pfx, clave)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    cfg = facturacion.configuracion(db)
    cfg.certificado = cifrar(pfx)
    cfg.clave_certificado = cifrar(clave)
    cfg.certificado_titular = cert.titular
    cfg.certificado_vence = cert.vence
    cfg.certificado_prueba = prueba
    return cert


@router.post("/sunat/certificado", response_model=SunatOut)
async def subir_certificado(request: Request, archivo: UploadFile = File(...), clave: str = Form(""),
                            db: Session = Depends(get_db),
                            actual: Usuario = Depends(requiere("configuracion.editar"))):
    pfx = await archivo.read(256 * 1024 + 1)
    if len(pfx) > 256 * 1024:
        raise HTTPException(400, "El certificado no puede pesar más de 256 KB")
    cert = _guardar_certificado(db, pfx, clave, prueba=False)
    if cert.vence < datetime.now(timezone.utc).replace(tzinfo=None):
        raise HTTPException(400, f"El certificado venció el {cert.vence:%d/%m/%Y}")
    registrar(db, request=request, usuario=actual, accion="EDITAR", entidad="configuracion_sunat", entidad_id=1,
              descripcion=f"Certificado digital de {cert.titular}, vence {cert.vence:%d/%m/%Y}")
    db.commit()
    return _sunat(db)


@router.post("/sunat/certificado-prueba", response_model=SunatOut)
def certificado_prueba(request: Request, db: Session = Depends(get_db),
                       actual: Usuario = Depends(requiere("configuracion.editar"))):
    cfg = facturacion.configuracion(db)
    if cfg.modo != "BETA":
        raise HTTPException(409, "El certificado de prueba solo sirve en el entorno beta de SUNAT")
    empresa = _empresa(db)
    if not (empresa.ruc and len(empresa.ruc) == 11):
        raise HTTPException(409, "Registre primero el RUC de la empresa")
    cert = _guardar_certificado(db, cert_svc.generar_prueba(empresa.ruc, empresa.razon_social), "", prueba=True)
    registrar(db, request=request, usuario=actual, accion="EDITAR", entidad="configuracion_sunat", entidad_id=1,
              descripcion=f"Certificado de prueba generado ({cert.titular})")
    db.commit()
    return _sunat(db)
