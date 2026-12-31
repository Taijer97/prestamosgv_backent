from datetime import timedelta
from decimal import Decimal

import pytest

from app.core.tiempo import ahora
from app.models import Empeno
from app.core.config import settings
from tests.conftest import ADMIN, API, PIN_PRUEBA, dni_de, login

CLIENTE = {"tipo_documento": "DNI", "numero_documento": "41234567", "nombres": "Luis", "apellido_paterno": "Rojas"}


def articulo(categoria_id=1, valor="1000.00", **kw):
    return {"categoria_id": categoria_id, "descripcion": "Laptop Lenovo IdeaPad 5", "marca": "Lenovo",
            "serie": "PF3XYZ", "estado_conservacion": "BUENO", "valor_tasacion": valor, **kw}


@pytest.fixture()
def base(client, admin):
    """Cliente, categoría conocida (10% mensual, 50%, 30 días, 15 gracia, mora 0.5, mínimo 15) y caja abierta."""
    cliente = client.post(f"{API}/clientes", headers=admin, json=CLIENTE).json()
    cat = client.post(f"{API}/categorias", headers=admin, json={
        "nombre": "Prueba", "porcentaje_prestamo": "50", "tasa_interes_mensual": "10", "plazo_dias": 30,
        "dias_gracia": 15, "tasa_mora_diaria": "0.5", "dias_minimos_cobro": 15}).json()
    r = client.post(f"{API}/caja/abrir", headers=admin, json={"monto_apertura": "2000"})
    assert r.status_code == 201, r.text
    return {"cliente": cliente, "cat": cat}


def crear(client, headers, base, monto="500.00", **kw):
    return client.post(f"{API}/empenos", headers=headers, json={
        "cliente_id": base["cliente"]["id"], "articulos": [articulo(base["cat"]["id"])], "monto_prestamo": monto, **kw})


def mover_fechas(db_session, empeno_id, dias_atras):
    """Simula el paso del tiempo retrocediendo las fechas del empeño."""
    with db_session() as s:
        e = s.get(Empeno, empeno_id)
        e.fecha_inicio -= timedelta(days=dias_atras)
        e.fecha_vencimiento -= timedelta(days=dias_atras)
        s.commit()


def test_requiere_caja_abierta(client, admin):
    cliente = client.post(f"{API}/clientes", headers=admin, json=CLIENTE).json()
    r = client.post(f"{API}/empenos", headers=admin, json={
        "cliente_id": cliente["id"], "articulos": [articulo()], "monto_prestamo": "100"})
    assert r.status_code == 409
    assert "caja" in r.json()["detail"].lower()


def test_limites_de_monto(client, admin, base):
    # Con permiso modificar_tasa se puede superar el máximo de la categoría (50% de 1000)...
    assert crear(client, admin, base, monto="600.00").status_code == 201
    # ...pero nunca el valor de tasación ni bajar del mínimo configurado
    assert crear(client, admin, base, monto="1500.00").status_code == 400
    assert crear(client, admin, base, monto="10.00").status_code == 400


def test_flujo_completo(client, admin, base, db_session):
    r = crear(client, admin, base)
    assert r.status_code == 201, r.text
    e = r.json()
    assert e["codigo"] == "PRINCIPAL-E000001"
    assert e["estado"] == "VIGENTE"
    assert e["plazo_dias"] == 30
    hoy = ahora().date()
    assert e["fecha_vencimiento"] == str(hoy + timedelta(days=30))
    assert Decimal(e["liquidacion"]["interes"]) == Decimal("25.00")  # 500 * 10% * 15/30

    caja = client.get(f"{API}/caja/actual", headers=admin).json()
    assert Decimal(caja["resumen"]["efectivo_esperado"]) == Decimal("1500.00")

    # Refrendo a los 20 días
    mover_fechas(db_session, e["id"], 20)
    r = client.post(f"{API}/empenos/{e['id']}/pagos", headers=admin, json={"metodo_pago": "EFECTIVO"})
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["tipo"] == "REFRENDO"
    assert Decimal(p["total"]) == Decimal("33.33")
    assert p["vencimiento_nuevo"] == str(hoy + timedelta(days=30))

    # Abono con Yape: exige número de operación
    r = client.post(f"{API}/empenos/{e['id']}/pagos", headers=admin, json={"monto_capital": "200", "metodo_pago": "YAPE"})
    assert r.status_code == 400
    r = client.post(f"{API}/empenos/{e['id']}/pagos", headers=admin,
                    json={"monto_capital": "200", "metodo_pago": "YAPE", "referencia": "123456"})
    assert r.json()["tipo"] == "ABONO"
    assert Decimal(r.json()["capital_despues"]) == Decimal("300.00")

    # No se puede abonar más del capital
    r = client.post(f"{API}/empenos/{e['id']}/pagos", headers=admin, json={"monto_capital": "301"})
    assert r.status_code == 400

    # Desempeño
    r = client.post(f"{API}/empenos/{e['id']}/pagos", headers=admin, json={"monto_capital": "300"})
    assert r.json()["tipo"] == "DESEMPENO"
    det = client.get(f"{API}/empenos/{e['id']}", headers=admin).json()
    assert det["estado"] == "DESEMPENADO"
    assert det["articulos"][0]["estado"] == "DEVUELTO"
    assert len(det["pagos"]) == 3
    assert client.post(f"{API}/empenos/{e['id']}/pagos", headers=admin, json={}).status_code == 409

    # Cierre de caja con diferencia
    resumen = client.get(f"{API}/caja/actual", headers=admin).json()["resumen"]
    esperado = Decimal(resumen["efectivo_esperado"])
    # Sin indicar lo recibido por Yape no se puede cerrar
    r = client.post(f"{API}/caja/cerrar", headers=admin, json={"efectivo_contado": str(esperado)})
    assert r.status_code == 400 and "Yape" in r.json()["detail"]
    yape = next(m for m in resumen["por_metodo"] if m["metodo"] == "YAPE")
    r = client.post(f"{API}/caja/cerrar", headers=admin,
                    json={"efectivo_contado": str(esperado - 10), "detalle_arqueo": {"100": 5},
                          "conteo_metodos": {"YAPE": {"contado": yape["neto"]}}})
    assert r.status_code == 200
    assert Decimal(r.json()["diferencia"]) == Decimal("-10.00")
    assert Decimal(r.json()["diferencia_total"]) == Decimal("-10.00")
    assert client.get(f"{API}/caja/actual", headers=admin).json() is None


def test_mora_gracia_y_remate(client, admin, base, db_session):
    e = crear(client, admin, base).json()
    mover_fechas(db_session, e["id"], 35)  # 5 días vencido
    det = client.get(f"{API}/empenos/{e['id']}", headers=admin).json()
    assert det["estado"] == "VENCIDO"
    assert det["liquidacion"]["dias_atraso"] == 5
    assert Decimal(det["liquidacion"]["mora"]) == Decimal("12.50")

    mover_fechas(db_session, e["id"], 20)  # 25 días vencido > 15 de gracia
    det = client.get(f"{API}/empenos/{e['id']}", headers=admin).json()
    assert det["estado"] == "REMATE"
    assert det["articulos"][0]["estado"] == "EN_REMATE"
    assert client.post(f"{API}/empenos/{e['id']}/pagos", headers=admin, json={}).status_code == 409


def test_descuento_requiere_autorizacion(client, admin, base):
    # Rol cajero sin permiso de descuento
    catalogo = client.get(f"{API}/permisos/catalogo", headers=admin).json()
    codigos = {"empenos.ver", "empenos.crear", "empenos.pagar", "caja.operar", "clientes.ver"}
    ids = [a["id"] for m in catalogo for a in m["acciones"] if a["codigo"] in codigos]
    rol = client.post(f"{API}/roles", headers=admin, json={"nombre": "Cajero", "permiso_ids": ids}).json()
    client.post(f"{API}/usuarios", headers=admin, json={"username": "caja1", "dni": dni_de("caja1"), "nombre_completo": "Caja Uno",
                "pin": PIN_PRUEBA, "rol_id": rol["id"], "sucursal_id": 1})
    cajero = login(client, "caja1")
    client.post(f"{API}/caja/abrir", headers=cajero, json={"monto_apertura": "1000"})

    # El cajero no puede superar el máximo de la categoría
    assert crear(client, cajero, base, monto="600").status_code == 400
    e = crear(client, cajero, base, monto="400").json()

    pago = {"descuento": "5", "motivo_descuento": "Cliente frecuente"}
    assert client.post(f"{API}/empenos/{e['id']}/pagos", headers=cajero, json=pago).status_code == 403
    malo = {**pago, "autorizacion": {"dni": settings.ADMIN_DNI, "pin": "975318"}}
    assert client.post(f"{API}/empenos/{e['id']}/pagos", headers=cajero, json=malo).status_code == 403
    bueno = {**pago, "autorizacion": ADMIN}
    r = client.post(f"{API}/empenos/{e['id']}/pagos", headers=cajero, json=bueno)
    assert r.status_code == 201, r.text
    assert r.json()["autorizado_por"]["username"] == "admin"
    assert Decimal(r.json()["total"]) == Decimal("15.00")  # 20 de interés - 5

    # El descuento no puede superar intereses + mora
    r = client.post(f"{API}/empenos/{e['id']}/pagos", headers=admin, json={"descuento": "100", "motivo_descuento": "x"})
    assert r.status_code == 400


def test_lista_negra_bloquea(client, admin, base):
    client.post(f"{API}/clientes/{base['cliente']['id']}/lista-negra", headers=admin,
                json={"en_lista_negra": True, "motivo": "Artículo con denuncia"})
    r = crear(client, admin, base)
    assert r.status_code == 409
    assert "lista negra" in r.json()["detail"]


def test_anular(client, admin, base):
    e = crear(client, admin, base).json()
    assert client.post(f"{API}/empenos/{e['id']}/anular", headers=admin, json={"motivo": "Err"}).status_code == 422
    r = client.post(f"{API}/empenos/{e['id']}/anular", headers=admin, json={"motivo": "Error de digitación"})
    assert r.json()["estado"] == "ANULADO"
    caja = client.get(f"{API}/caja/actual", headers=admin).json()
    assert Decimal(caja["resumen"]["efectivo_esperado"]) == Decimal("2000.00")


def test_condiciones_personalizadas(client, admin, base):
    cond = {"tasa_interes_mensual": "8", "tasa_mora_diaria": "0.3", "plazo_dias": 60, "dias_gracia": 10,
            "dias_minimos_cobro": 10}
    e = crear(client, admin, base, condiciones=cond).json()
    assert e["plazo_dias"] == 60
    assert Decimal(e["tasa_interes_mensual"]) == Decimal("8")


def test_busqueda_y_pdfs(client, admin, base):
    e = crear(client, admin, base).json()
    assert client.get(f"{API}/empenos", headers=admin, params={"q": "41234567"}).json()["total"] == 1
    assert client.get(f"{API}/empenos", headers=admin, params={"q": "PF3XYZ"}).json()["total"] == 1
    assert client.get(f"{API}/empenos", headers=admin, params={"estado": "ACTIVOS"}).json()["total"] == 1
    p = client.post(f"{API}/empenos/{e['id']}/pagos", headers=admin, json={}).json()
    sesion = client.get(f"{API}/caja/actual", headers=admin).json()["id"]
    for url in (f"/empenos/{e['id']}/contrato.pdf", f"/empenos/{e['id']}/declaracion-jurada.pdf", f"/empenos/{e['id']}/ticket.pdf",
                f"/empenos/pagos/{p['id']}/ticket.pdf", f"/caja/sesiones/{sesion}/reporte.pdf"):
        r = client.get(f"{API}{url}", headers=admin)
        assert r.status_code == 200, url
        assert r.content.startswith(b"%PDF")
    resumen = client.get(f"{API}/dashboard/resumen", headers=admin).json()
    assert resumen["empenos_activos"] == 1
    assert resumen["caja_abierta"] is True


def test_movimientos_manuales(client, admin, base):
    r = client.post(f"{API}/caja/movimientos", headers=admin,
                    json={"tipo": "EGRESO", "monto": "5000", "descripcion": "Pago de luz"})
    assert r.status_code == 400  # efectivo insuficiente
    r = client.post(f"{API}/caja/movimientos", headers=admin,
                    json={"tipo": "EGRESO", "monto": "120", "descripcion": "Pago de luz"})
    assert r.status_code == 201
    caja = client.get(f"{API}/caja/actual", headers=admin).json()
    assert Decimal(caja["resumen"]["efectivo_esperado"]) == Decimal("1880.00")


def test_cierre_cuadra_cada_medio_de_pago(client, admin, base):
    e = crear(client, admin, base).json()  # desembolso en efectivo
    for metodo, ref in (("YAPE", "111"), ("YAPE", "222"), ("TRANSFERENCIA", "OP9")):
        client.post(f"{API}/caja/movimientos", headers=admin,
                    json={"tipo": "INGRESO", "monto": "50", "metodo_pago": metodo, "referencia": ref, "descripcion": "Prueba"})
    caja = client.get(f"{API}/caja/actual", headers=admin).json()
    yape_ids = [m["id"] for m in caja["movimientos"] if m["metodo_pago"] == "YAPE"]
    efectivo = caja["resumen"]["efectivo_esperado"]

    # Un medio sin movimientos no se acepta
    r = client.post(f"{API}/caja/cerrar", headers=admin, json={"efectivo_contado": efectivo, "conteo_metodos": {
        "YAPE": {"contado": "100"}, "TRANSFERENCIA": {"contado": "50"}, "PLIN": {"contado": "0"}}})
    assert r.status_code == 400

    # Por Yape solo llegó una de las dos operaciones
    r = client.post(f"{API}/caja/cerrar", headers=admin, json={"efectivo_contado": efectivo, "conteo_metodos": {
        "YAPE": {"contado": "50", "verificados": yape_ids[:1] + [999999]},
        "TRANSFERENCIA": {"contado": "50"}}})
    assert r.status_code == 200, r.text
    s = r.json()
    assert Decimal(s["diferencia"]) == 0
    assert Decimal(s["diferencia_total"]) == Decimal("-50.00")
    yape = s["arqueo_metodos"]["YAPE"]
    assert Decimal(yape["esperado"]) == 100 and Decimal(yape["diferencia"]) == -50
    assert yape["verificados"] == yape_ids[:1] and yape["operaciones"] == 2  # ignora ids ajenos
    assert Decimal(s["arqueo_metodos"]["TRANSFERENCIA"]["diferencia"]) == 0
    pdf = client.get(f"{API}/caja/sesiones/{s['id']}/reporte.pdf", headers=admin)
    assert pdf.content.startswith(b"%PDF")
    lista = client.get(f"{API}/caja/sesiones", headers=admin).json()["items"][0]
    assert Decimal(lista["diferencia_total"]) == Decimal("-50.00")
