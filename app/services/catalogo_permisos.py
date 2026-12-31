"""Catálogo de permisos del sistema.

Cada permiso es `modulo.accion`. Al agregar un módulo en fases siguientes basta con
añadirlo aquí: el seed sincroniza la tabla `permisos` al arrancar.
"""

CRUD = ["ver", "crear", "editar", "eliminar"]

NOMBRES_ACCION = {
    "ver": "Ver",
    "crear": "Crear",
    "editar": "Editar",
    "eliminar": "Eliminar",
    "lista_negra": "Gestionar lista negra",
    "pagar": "Registrar pagos",
    "anular": "Anular",
    "descuento": "Autorizar descuentos",
    "modificar_tasa": "Modificar tasas y montos",
    "operar": "Abrir y cerrar caja",
    "movimientos": "Ingresos y egresos manuales",
    "ver_todas": "Ver todas las cajas",
    "aprobar": "Aprobar o rechazar",
    "desembolsar": "Desembolsar",
    "cancelar": "Cancelar",
    "enviar": "Enviar",
    "emitir": "Emitir",
    "entrega_voluntaria": "Recibir entregas voluntarias (remate anticipado) de",
    "todas": "Trabajar en todas las sedes y ver el consolidado de",
    "gestionar": "Habilitar apartados, poner marcadores y publicar avisos: modo",
}

# modulo -> (nombre visible, acciones)
MODULOS: dict[str, tuple[str, list[str]]] = {
    "clientes": ("Clientes", CRUD + ["lista_negra"]),
    "empenos": ("Empeños", ["ver", "crear", "pagar", "anular", "descuento", "modificar_tasa", "entrega_voluntaria"]),
    "prestamos": ("Préstamos", ["ver", "crear", "aprobar", "desembolsar", "pagar", "anular", "descuento"]),
    "inventario": ("Inventario", ["ver", "editar", "descuento"]),
    "ventas": ("Ventas", ["ver", "crear", "anular"]),
    "apartados": ("Apartados", ["ver", "crear", "pagar", "cancelar"]),
    "compras": ("Compras de artículos", ["ver", "crear", "anular"]),
    "gastos": ("Gastos", ["ver", "crear", "anular"]),
    "reportes": ("Reportes", ["ver"]),
    "notificaciones": ("Recordatorios WhatsApp", ["ver", "enviar", "editar"]),
    "facturacion": ("Facturación electrónica", ["ver", "emitir", "anular"]),
    "caja": ("Caja", ["operar", "movimientos", "ver_todas"]),
    "categorias": ("Categorías de artículos", CRUD),
    "productos_prestamo": ("Productos de préstamo", CRUD),
    "usuarios": ("Usuarios", CRUD),
    "roles": ("Roles y permisos", CRUD),
    "sucursales": ("Sucursales", CRUD + ["todas"]),
    "configuracion": ("Configuración", ["ver", "editar"]),
    "auditoria": ("Auditoría", ["ver"]),
    "desarrollador": ("Desarrollador", ["gestionar"]),
}


def catalogo() -> list[tuple[str, str, str, str]]:
    """Devuelve (codigo, modulo, accion, descripcion) de todos los permisos."""
    items = []
    for modulo, (nombre, acciones) in MODULOS.items():
        for accion in acciones:
            items.append(
                (f"{modulo}.{accion}", modulo, accion, f"{NOMBRES_ACCION.get(accion, accion)} {nombre.lower()}")
            )
    return items


# Solo el rol Desarrollador los tiene: no se asignan a otros roles ni los tiene el Administrador
EXCLUSIVOS_DESARROLLADOR = frozenset({"desarrollador.gestionar", "auditoria.ver"})
MODULOS_DESARROLLADOR = frozenset(c.split(".")[0] for c in EXCLUSIVOS_DESARROLLADOR)


def todos_los_codigos() -> set[str]:
    return {c[0] for c in catalogo()}
