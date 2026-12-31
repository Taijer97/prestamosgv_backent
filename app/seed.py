"""Datos iniciales idempotentes: permisos, rol Administrador, empresa, sucursal, parámetros y admin.

Uso: python -m app.seed
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, settings
from app.core.database import SessionLocal
from app.core.pin import pin_debil, validar_dni
from app.core.security import hash_password
from decimal import Decimal

from app.models import PlantillaMensaje, Categoria, Empresa, MetodoPago, Parametro, Permiso, ProductoPrestamo, Rol, Sucursal, Usuario
from app.services.catalogo_permisos import catalogo

# codigo, nombre, es_efectivo, requiere_referencia
METODOS_PAGO = [
    ("EFECTIVO", "Efectivo", True, False),
    ("YAPE", "Yape", False, True),
    ("PLIN", "Plin", False, True),
    ("TRANSFERENCIA", "Transferencia bancaria", False, True),
    ("TARJETA", "Tarjeta débito/crédito", False, True),
]

# Valores iniciales de referencia: el negocio debe revisarlos en Categorías.
# nombre, % préstamo, tasa mensual %, plazo, gracia, mora diaria %, días mínimos
CATEGORIAS = [
    ("Celulares y tablets", "50", "15", 30, 15, "0.5", 15),
    ("Laptops y computadoras", "50", "12", 30, 15, "0.5", 15),
    ("Televisores y audio", "45", "12", 30, 15, "0.5", 15),
    ("Electrodomésticos", "40", "12", 30, 15, "0.5", 15),
    ("Herramientas", "45", "10", 30, 15, "0.5", 15),
    ("Consolas y videojuegos", "50", "12", 30, 15, "0.5", 15),
    ("Instrumentos musicales", "45", "10", 30, 15, "0.5", 15),
    ("Motos y bicicletas", "40", "8", 60, 30, "0.3", 30),
    ("Otros", "35", "15", 30, 15, "0.5", 15),
]

# nombre, tasa mensual %, método, mora diaria %, gracia mora, mín, máx, cuotas máx, frecuencias, requiere aval
PRODUCTOS_PRESTAMO = [
    ("Préstamo personal", "5", "FRANCES", "0.3", 3, "300", "5000", 12, "SEMANAL,QUINCENAL,MENSUAL", False),
    ("Préstamo comercial", "4", "FRANCES", "0.3", 3, "1000", "20000", 24, "QUINCENAL,MENSUAL", True),
    ("Préstamo diario / semanal", "8", "FLAT", "0.5", 1, "100", "2000", 12, "SEMANAL", False),
]

OPCIONES_PARAMETROS = {"whatsapp_modo": "ENLACE,API"}

PLANTILLAS = [
    ("EMPENO_POR_VENCER", "Empeño por vencer",
     "Hola {cliente}, le recordamos que su empeño {codigo} vence el {fecha}. Para renovarlo solo necesita "
     "pagar {monto} de intereses. {empresa} - {telefono}"),
    ("EMPENO_VENCIDO", "Empeño vencido (en gracia)",
     "Hola {cliente}, su empeño {codigo} venció. Tiene plazo hasta el {fecha} para renovarlo o recogerlo; "
     "después pasará a remate. Monto para renovar hoy: {monto}. {empresa} - {telefono}"),
    ("CUOTA_POR_VENCER", "Cuota de préstamo por vencer",
     "Hola {cliente}, le recordamos que la cuota de su préstamo {codigo} por {monto} vence el {fecha}. "
     "{empresa} - {telefono}"),
    ("CUOTA_VENCIDA", "Cuota de préstamo vencida",
     "Hola {cliente}, su préstamo {codigo} tiene un pago vencido desde el {fecha}. Deuda vencida a hoy: "
     "{monto}. Regularice para evitar más mora. {empresa} - {telefono}"),
    ("APARTADO_POR_VENCER", "Apartado por vencer",
     "Hola {cliente}, su apartado {codigo} tiene saldo de {monto} y vence el {fecha}. Complete el pago para "
     "recoger su artículo. {empresa} - {telefono}"),
]

PARAMETROS_INICIALES = [
    ("whatsapp_modo", "ENLACE", "texto", "notificaciones",
     "Forma de envío: ENLACE (abre WhatsApp con el mensaje listo) o API (envío automático con WhatsApp Cloud API)"),
    ("recordatorio_empeno_dias_antes", "3", "entero", "notificaciones", "Avisar vencimiento de empeños (días antes)"),
    ("recordatorio_cuota_dias_antes", "1", "entero", "notificaciones", "Avisar cuotas de préstamo (días antes)"),
    ("recordatorio_apartado_dias_antes", "3", "entero", "notificaciones", "Avisar fin de plazo de apartados (días antes)"),
    ("recordatorio_hora_envio", "9", "entero", "notificaciones", "Hora a partir de la cual se generan y envían (0-23)"),
    ("facturacion_serie_boleta", "B001", "texto", "impuestos", "Serie de boletas por defecto"),
    ("facturacion_serie_factura", "F001", "texto", "impuestos", "Serie de facturas por defecto"),
    ("facturacion_serie_nc_boleta", "BC01", "texto", "impuestos", "Serie de notas de crédito de boletas"),
    ("facturacion_serie_nc_factura", "FC01", "texto", "impuestos", "Serie de notas de crédito de facturas"),
    ("facturacion_monto_boleta_sin_dni", "700", "decimal", "impuestos",
     "Monto máximo de boleta sin documento del cliente (S/)"),
    ("apartado_dias_plazo", "30", "entero", "ventas", "Días para completar el pago de un apartado"),
    ("apartado_porcentaje_inicial", "20", "decimal", "ventas", "Pago inicial mínimo de un apartado (%)"),
    ("apartado_penalidad_porcentaje", "10", "decimal", "ventas", "Penalidad al cancelar un apartado (% de lo pagado)"),
    ("inventario_margen_remate", "0", "decimal", "ventas",
     "Margen sugerido sobre la tasación para artículos de remate (%); 0 = vender a precio de tasación"),
    ("empeno_bloquear_lista_negra", "true", "booleano", "empenos", "Impedir empeños a clientes en lista negra"),
    ("empeno_monto_minimo", "20", "decimal", "empenos", "Monto mínimo de préstamo (S/)"),
    # clave, valor, tipo, grupo, descripción
    ("moneda_simbolo", "S/", "texto", "general", "Símbolo de la moneda"),
    ("moneda_codigo", "PEN", "texto", "general", "Código ISO de la moneda"),
    ("igv_porcentaje", "18", "decimal", "impuestos", "Porcentaje de IGV"),
    ("facturacion_electronica_activa", "false", "booleano", "impuestos", "Emitir comprobantes electrónicos SUNAT"),
    ("ticket_ancho_mm", "80", "entero", "impresion", "Ancho del papel de la ticketera (mm)"),
    ("ticket_pie", "Gracias por su preferencia", "texto", "impresion", "Texto al pie de los tickets"),
    ("whatsapp_activo", "false", "booleano", "notificaciones", "Enviar recordatorios por WhatsApp"),
    ("cliente_mayoria_edad", "18", "entero", "clientes", "Edad mínima para registrar un cliente"),
]


def sincronizar_permisos(db: Session) -> None:
    existentes = {p.codigo: p for p in db.scalars(select(Permiso))}
    for codigo, modulo, accion, descripcion in catalogo():
        permiso = existentes.get(codigo)
        if permiso is None:
            db.add(Permiso(codigo=codigo, modulo=modulo, accion=accion, descripcion=descripcion))
        else:
            permiso.descripcion = descripcion


def ejecutar(db: Session) -> None:
    sincronizar_permisos(db)

    admin_rol = db.scalar(select(Rol).where(Rol.es_sistema.is_(True), Rol.es_desarrollador.is_(False)))
    if admin_rol is None:
        admin_rol = Rol(nombre="Administrador", descripcion="Acceso total al sistema", es_sistema=True)
        db.add(admin_rol)
    dev_rol = _rol_desarrollador(db)

    if db.get(Empresa, 1) is None:
        db.add(
            Empresa(
                id=1,
                razon_social="EMPEÑOS Y PRÉSTAMOS G&V",
                nombre_comercial="Empeños y Préstamos G&V",
            )
        )

    sucursal = db.scalar(select(Sucursal).order_by(Sucursal.id))
    if sucursal is None:
        sucursal = Sucursal(codigo="PRINCIPAL", nombre="Sede Principal")
        db.add(sucursal)

    claves = set(db.scalars(select(Parametro.clave)))
    for clave, valor, tipo, grupo, descripcion in PARAMETROS_INICIALES:
        if clave not in claves:
            db.add(Parametro(clave=clave, valor=valor, tipo=tipo, grupo=grupo, descripcion=descripcion))

    metodos = set(db.scalars(select(MetodoPago.codigo)))
    for orden, (codigo, nombre, efectivo, ref) in enumerate(METODOS_PAGO):
        if codigo not in metodos:
            db.add(MetodoPago(codigo=codigo, nombre=nombre, es_efectivo=efectivo, requiere_referencia=ref, orden=orden))

    if db.scalar(select(Categoria).limit(1)) is None:
        for nombre, pct, tasa, plazo, gracia, mora, minimo in CATEGORIAS:
            db.add(
                Categoria(
                    nombre=nombre,
                    porcentaje_prestamo=Decimal(pct),
                    tasa_interes_mensual=Decimal(tasa),
                    plazo_dias=plazo,
                    dias_gracia=gracia,
                    tasa_mora_diaria=Decimal(mora),
                    dias_minimos_cobro=minimo,
                )
            )

    if db.scalar(select(ProductoPrestamo).limit(1)) is None:
        for nombre, tasa, metodo, mora, gracia, minimo, maximo, cuotas, frec, aval in PRODUCTOS_PRESTAMO:
            db.add(ProductoPrestamo(
                nombre=nombre, tasa_interes_mensual=Decimal(tasa), metodo_calculo=metodo,
                tasa_mora_diaria=Decimal(mora), dias_gracia_mora=gracia, monto_minimo=Decimal(minimo),
                monto_maximo=Decimal(maximo), cuotas_maximas=cuotas, frecuencias=frec, requiere_aval=aval,
            ))

    tipos = set(db.scalars(select(PlantillaMensaje.tipo)))
    for tipo, nombre, texto in PLANTILLAS:
        if tipo not in tipos:
            db.add(PlantillaMensaje(tipo=tipo, nombre=nombre, texto=texto))
    for clave, opciones in OPCIONES_PARAMETROS.items():
        p = db.get(Parametro, clave)
        if p is not None:
            p.opciones = opciones

    db.flush()
    _administrador(db, admin_rol, sucursal)
    db.flush()
    _desarrollador(db, dev_rol, sucursal)
    db.commit()


def _rol_desarrollador(db: Session) -> Rol:
    """Rol Desarrollador, protegido como el Administrador. Si ya había un rol con ese nombre, lo convierte."""
    rol = db.scalar(select(Rol).where(Rol.es_desarrollador.is_(True)))
    if rol is None:
        rol = db.scalar(select(Rol).where(Rol.nombre == "Desarrollador"))
        if rol is None:
            rol = Rol(nombre="Desarrollador")
            db.add(rol)
        rol.es_sistema = rol.es_desarrollador = rol.activo = True
        rol.descripcion = "Acceso total al sistema, más el apartado Desarrollador y la auditoría"
        rol.permisos = []
    return rol


def _desarrollador(db: Session, dev_rol: Rol, sucursal: Sucursal) -> None:
    """Crea el primer desarrollador con DEV_DNI y DEV_PIN, si se definieron y aún no hay ninguno."""
    if not (settings.DEV_DNI and settings.DEV_PIN):
        return
    if db.scalar(select(Usuario).join(Rol).where(Rol.es_desarrollador.is_(True)).limit(1)):
        return
    dni = validar_dni(settings.DEV_DNI)
    motivo = pin_debil(settings.DEV_PIN, dni)
    if motivo:
        raise RuntimeError(f"DEV_PIN no es válido: {motivo}")
    existente = db.scalar(select(Usuario).where(Usuario.dni == dni))
    if existente is not None:  # ese DNI ya es un usuario: pasa a ser desarrollador
        existente.rol_id = dev_rol.id
        return
    username = "desarrollador"
    if db.scalar(select(Usuario).where(Usuario.username == username)):
        username = f"dev{dni}"
    db.add(Usuario(
        username=username, dni=dni, nombre_completo="Desarrollador del sistema",
        password_hash=hash_password(settings.DEV_PIN), rol_id=dev_rol.id, sucursal_id=sucursal.id,
        sedes=[sucursal], debe_cambiar_password=True,
    ))


def _administrador(db: Session, admin_rol: Rol, sucursal: Sucursal) -> None:
    """Crea el primer administrador con ADMIN_DNI y ADMIN_PIN.

    Si el administrador ya existe pero no tiene DNI (bases anteriores al ingreso con DNI y PIN), se le asignan
    ADMIN_DNI y ADMIN_PIN para que pueda entrar; deberá cambiar el PIN en su primer ingreso.
    """
    if settings.ENVIRONMENT == "production" and settings.ADMIN_PIN == Settings.model_fields["ADMIN_PIN"].default:
        raise RuntimeError("Defina ADMIN_DNI y ADMIN_PIN en el entorno antes de ejecutar en producción.")
    dni = validar_dni(settings.ADMIN_DNI)
    motivo = pin_debil(settings.ADMIN_PIN, dni)
    if motivo:
        raise RuntimeError(f"ADMIN_PIN no es válido: {motivo}")
    if db.scalar(select(Usuario).limit(1)) is None:
        db.add(Usuario(
            username=settings.ADMIN_USERNAME.lower(), dni=dni, nombre_completo="Administrador del sistema",
            password_hash=hash_password(settings.ADMIN_PIN), rol_id=admin_rol.id, sucursal_id=sucursal.id,
            sedes=[sucursal], debe_cambiar_password=True,
        ))
        return
    admin = db.scalar(select(Usuario).where(Usuario.username == settings.ADMIN_USERNAME.lower()))
    if admin is None or admin.dni:
        return
    otro = db.scalar(select(Usuario).where(Usuario.dni == dni))
    if otro is not None:
        raise RuntimeError(f"ADMIN_DNI ya está asignado al usuario {otro.username}")
    admin.dni = dni
    admin.password_hash = hash_password(settings.ADMIN_PIN)
    admin.debe_cambiar_password = True
    admin.intentos_fallidos = 0
    admin.bloqueado_hasta = None
    admin.token_version += 1
    print(f"Se asignó ADMIN_DNI y ADMIN_PIN al usuario {admin.username}: ingrese con ellos y cambie el PIN.")


if __name__ == "__main__":
    with SessionLocal() as sesion:
        ejecutar(sesion)
    print("Datos iniciales listos.")
