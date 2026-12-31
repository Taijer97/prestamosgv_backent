from datetime import timedelta
from decimal import Decimal

import pytest

from app.core.tiempo import ahora
from app.models import Apartado, Empeno
from tests.conftest import ADMIN, API, PIN_PRUEBA, dni_de, login

CLIENTE = {"tipo_documento": "DNI", "numero_documento": "47896512", "nombres": "Jorge", "apellido_paterno": "Paz"}


@pytest.fixture()
def base(client, admin):
    cliente = client.post(f"{API}/clientes", headers=admin, json=CLIENTE).json()
    client.post(f"{API}/caja/abrir", headers=admin, json={"monto_apertura": "3000"})
    return {"cliente": cliente}


def efectivo(client, headers):
    return Decimal(client.get(f"{API}/caja/actual", headers=headers).json()["resumen"]["efectivo_esperado"])


def comprar(client, headers, base, precio_venta="300", **kw):
    articulo = {"categoria_id": 1, "descripcion": "Celular Samsung A54", "serie": "IMEI123", "estado_conservacion": "BUENO",
                "precio_compra": "200", "precio_venta": precio_venta}
    r = client.post(f"{API}/compras", headers=headers, json={"cliente_id": base["cliente"]["id"], "articulos": [articulo], **kw})
    assert r.status_code == 201, r.text
    return r.json()


def test_remate_pasa_a_inventario(client, admin, base, db_session):
    e = client.post(f"{API}/empenos", headers=admin, json={
        "cliente_id": base["cliente"]["id"], "monto_prestamo": "400",
        "articulos": [{"categoria_id": 1, "descripcion": "Tablet", "estado_conservacion": "BUENO", "valor_tasacion": "600"},
                      {"categoria_id": 1, "descripcion": "Celular", "estado_conservacion": "BUENO", "valor_tasacion": "200"}],
    }).json()
    with db_session() as s:
        emp = s.get(Empeno, e["id"])
        emp.fecha_inicio -= timedelta(days=60)
        emp.fecha_vencimiento -= timedelta(days=60)
        s.commit()
    inv = client.get(f"{API}/inventario", headers=admin, params={"origen": "REMATE"}).json()
    assert inv["total"] == 2
    costos = sorted(Decimal(p["costo"]) for p in inv["items"])
    assert costos == [Decimal("100.00"), Decimal("300.00")]  # 400 repartido según tasación 600/200
    assert all(p["estado"] == "POR_PRECIAR" for p in inv["items"])
    # Idempotente: no se duplica
    assert client.get(f"{API}/inventario", headers=admin, params={"origen": "REMATE"}).json()["total"] == 2

    # No se vende sin revisar precio; al fijarlo queda disponible
    p = inv["items"][0]
    r = client.post(f"{API}/ventas", headers=admin, json={"lineas": [{"producto_id": p["id"], "precio": "100"}]})
    assert r.status_code == 409
    r = client.put(f"{API}/inventario/{p['id']}", headers=admin, json={
        "descripcion": p["descripcion"], "estado_conservacion": "BUENO", "precio_venta": "450", "precio_minimo": "380"})
    assert r.json()["estado"] == "DISPONIBLE"


def test_compra_y_venta(client, admin, base):
    c = comprar(client, admin, base)
    assert c["codigo"] == "PRINCIPAL-C000001"
    assert efectivo(client, admin) == Decimal("2800.00")
    prod = c["productos"][0]
    assert prod["estado"] == "DISPONIBLE" and Decimal(prod["costo"]) == 200

    # Verificación de serie
    assert client.get(f"{API}/compras/verificar-serie/IMEI123", headers=admin).json()[0]["tipo"] == "INVENTARIO"

    # Precio mayor al de lista no permitido
    r = client.post(f"{API}/ventas", headers=admin, json={"lineas": [{"producto_id": prod["id"], "precio": "350"}]})
    assert r.status_code == 400
    r = client.post(f"{API}/ventas", headers=admin, json={"lineas": [{"producto_id": prod["id"], "precio": "280"}]})
    assert r.status_code == 201, r.text
    v = r.json()
    assert Decimal(v["descuento"]) == 20 and Decimal(v["total"]) == 280
    assert Decimal(v["igv"]) == Decimal("42.71")
    assert efectivo(client, admin) == Decimal("3080.00")
    # Ya vendido
    r = client.post(f"{API}/ventas", headers=admin, json={"lineas": [{"producto_id": prod["id"], "precio": "280"}]})
    assert r.status_code == 409

    # Anular venta: el artículo vuelve a estar disponible y sale el dinero
    r = client.post(f"{API}/ventas/{v['id']}/anular", headers=admin, json={"motivo": "Cliente se arrepintió"})
    assert r.json()["estado"] == "ANULADA"
    assert client.get(f"{API}/inventario/{prod['id']}", headers=admin).json()["estado"] == "DISPONIBLE"
    assert efectivo(client, admin) == Decimal("2800.00")

    for url in (f"/ventas/{v['id']}/ticket.pdf", f"/compras/{c['id']}/constancia.pdf", f"/compras/{c['id']}/declaracion-jurada.pdf", f"/inventario/{prod['id']}/etiqueta.pdf"):
        r = client.get(f"{API}{url}", headers=admin)
        assert r.status_code == 200 and r.content.startswith(b"%PDF"), url


def test_descuento_bajo_minimo_requiere_autorizacion(client, admin, base):
    prod = comprar(client, admin, base)["productos"][0]  # mínimo = costo 200
    catalogo = client.get(f"{API}/permisos/catalogo", headers=admin).json()
    ids = [a["id"] for m in catalogo for a in m["acciones"] if a["codigo"] in {"ventas.crear", "caja.operar"}]
    rol = client.post(f"{API}/roles", headers=admin, json={"nombre": "Vendedor", "permiso_ids": ids}).json()
    client.post(f"{API}/usuarios", headers=admin, json={"username": "vende1", "dni": dni_de("vende1"), "nombre_completo": "Vendedor Uno",
                "pin": PIN_PRUEBA, "rol_id": rol["id"], "sucursal_id": 1})
    vendedor = login(client, "vende1")
    client.post(f"{API}/caja/abrir", headers=vendedor, json={"monto_apertura": "0"})
    linea = {"lineas": [{"producto_id": prod["id"], "precio": "150"}]}
    assert client.post(f"{API}/ventas", headers=vendedor, json=linea).status_code == 403
    r = client.post(f"{API}/ventas", headers=vendedor, json={**linea, "autorizacion": ADMIN})
    assert r.status_code == 201, r.text
    assert r.json()["autorizado_por"]["username"] == "admin"


def test_apartado_completo(client, admin, base):
    prod = comprar(client, admin, base)["productos"][0]
    datos = {"cliente_id": base["cliente"]["id"], "lineas": [{"producto_id": prod["id"], "precio": "300"}]}
    assert client.post(f"{API}/apartados", headers=admin, json={**datos, "pago_inicial": "30"}).status_code == 400  # < 20%
    r = client.post(f"{API}/apartados", headers=admin, json={**datos, "pago_inicial": "100"})
    assert r.status_code == 201, r.text
    a = r.json()
    assert Decimal(a["saldo"]) == 200
    assert client.get(f"{API}/inventario/{prod['id']}", headers=admin).json()["estado"] == "APARTADO"

    assert client.post(f"{API}/apartados/{a['id']}/abonos", headers=admin, json={"monto": "250"}).status_code == 400
    pago = client.post(f"{API}/apartados/{a['id']}/abonos", headers=admin, json={"monto": "200"}).json()
    assert Decimal(pago["saldo_despues"]) == 0
    a = client.get(f"{API}/apartados/{a['id']}", headers=admin).json()
    assert a["estado"] == "COMPLETADO" and a["venta_id"]
    assert client.get(f"{API}/inventario/{prod['id']}", headers=admin).json()["estado"] == "VENDIDO"
    venta = client.get(f"{API}/ventas/{a['venta_id']}", headers=admin).json()
    assert Decimal(venta["total"]) == 300 and venta["apartado_id"] == a["id"]
    # La caja recibió 100 + 200 (no se duplica al generar la venta)
    assert efectivo(client, admin) == Decimal("3100.00")
    r = client.get(f"{API}/apartados/pagos/{pago['id']}/ticket.pdf", headers=admin)
    assert r.content.startswith(b"%PDF")


def test_apartado_elige_igv(client, admin, base):
    """El apartado guarda si es con IGV o exonerado y la venta que genera al completarse lo respeta."""
    prod = comprar(client, admin, base)["productos"][0]
    datos = {"cliente_id": base["cliente"]["id"], "lineas": [{"producto_id": prod["id"], "precio": "300"}]}
    a = client.post(f"{API}/apartados", headers=admin, json={**datos, "pago_inicial": "100", "afectacion_igv": "EXONERADO"}).json()
    assert a["afectacion_igv"] == "EXONERADO"
    client.post(f"{API}/apartados/{a['id']}/abonos", headers=admin, json={"monto": "200"})
    a = client.get(f"{API}/apartados/{a['id']}", headers=admin).json()
    venta = client.get(f"{API}/ventas/{a['venta_id']}", headers=admin).json()
    assert venta["afectacion_igv"] == "EXONERADO" and Decimal(venta["igv"]) == 0

    # Sin elegir: la de la sede (gravada), con su IGV incluido
    prod = comprar(client, admin, base)["productos"][0]
    a = client.post(f"{API}/apartados", headers=admin, json={
        "cliente_id": base["cliente"]["id"], "lineas": [{"producto_id": prod["id"], "precio": "300"}], "pago_inicial": "300"}).json()
    assert a["afectacion_igv"] == "GRAVADO"
    venta = client.get(f"{API}/ventas/{a['venta_id']}", headers=admin).json()
    assert venta["afectacion_igv"] == "GRAVADO" and Decimal(venta["igv"]) == Decimal("45.76")


def test_apartado_cancelado_con_penalidad(client, admin, base, db_session):
    prod = comprar(client, admin, base)["productos"][0]
    a = client.post(f"{API}/apartados", headers=admin, json={
        "cliente_id": base["cliente"]["id"], "lineas": [{"producto_id": prod["id"], "precio": "300"}],
        "pago_inicial": "100"}).json()
    with db_session() as s:
        s.get(Apartado, a["id"]).fecha_limite = ahora().date() - timedelta(days=1)
        s.commit()
    assert client.get(f"{API}/apartados", headers=admin, params={"vencidos": True}).json()["total"] == 1
    r = client.post(f"{API}/apartados/{a['id']}/cancelar", headers=admin, json={"motivo": "No completó el pago"})
    a = r.json()
    assert a["estado"] == "CANCELADO"
    assert Decimal(a["penalidad"]) == 10 and Decimal(a["devuelto"]) == 90
    assert client.get(f"{API}/inventario/{prod['id']}", headers=admin).json()["estado"] == "DISPONIBLE"
    assert efectivo(client, admin) == Decimal("2810.00")  # 3000 - 200 compra + 100 - 90


def test_anular_compra(client, admin, base):
    c = comprar(client, admin, base)
    r = client.post(f"{API}/compras/{c['id']}/anular", headers=admin, json={"motivo": "Artículo con reporte"})
    assert r.json()["estado"] == "ANULADA"
    assert r.json()["productos"][0]["estado"] == "BAJA"
    assert efectivo(client, admin) == Decimal("3000.00")


def test_gastos_y_resultado(client, admin, base):
    assert client.post(f"{API}/gastos", headers=admin, json={"categoria": "Inventada", "descripcion": "x x x", "monto": "10"}).status_code == 400
    r = client.post(f"{API}/gastos", headers=admin, json={"categoria": "Servicios", "descripcion": "Luz de noviembre", "monto": "150"})
    assert r.status_code == 201, r.text
    client.post(f"{API}/gastos", headers=admin, json={"categoria": "Alquiler", "descripcion": "Local", "monto": "1200",
                                                      "desde_caja": False, "metodo_pago": "TRANSFERENCIA", "referencia": "OP1"})
    assert efectivo(client, admin) == Decimal("2850.00")  # solo el gasto desde caja

    prod = comprar(client, admin, base)["productos"][0]
    client.post(f"{API}/ventas", headers=admin, json={"lineas": [{"producto_id": prod["id"], "precio": "300"}]})
    hoy = str(ahora().date())
    res = client.get(f"{API}/reportes/resultado", headers=admin, params={"desde": hoy, "hasta": hoy}).json()
    assert Decimal(res["ventas"]["margen"]) == 100
    assert Decimal(res["total_gastos"]) == 1350
    assert Decimal(res["utilidad"]) == Decimal("-1250")

    g = client.get(f"{API}/gastos", headers=admin).json()["items"][0]
    client.post(f"{API}/gastos/{g['id']}/anular", headers=admin, json={"motivo": "Registrado por error"})
    res = client.get(f"{API}/reportes/resultado", headers=admin, params={"desde": hoy, "hasta": hoy}).json()
    assert Decimal(res["total_gastos"]) < 1350
