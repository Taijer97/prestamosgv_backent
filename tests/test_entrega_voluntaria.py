"""Entrega voluntaria (remate anticipado): el cliente deja los bienes y con ellos cancela su deuda."""

from datetime import date
from decimal import Decimal

from app.core.config import settings
from tests.conftest import ADMIN, API, login_dev
from tests.test_empenos import base, crear, mover_fechas  # noqa: F401  (fixture base)
from tests.test_tiempo_real import crear_usuario


def efectivo(client, headers) -> Decimal:
    return Decimal(client.get(f"{API}/caja/actual", headers=headers).json()["resumen"]["efectivo_esperado"])


def entregar(client, headers, empeno_id, **kw):
    return client.post(f"{API}/empenos/{empeno_id}/entrega-voluntaria", headers=headers,
                       json={"motivo": "No puede pagar, deja el artículo", **kw})


def test_entrega_sin_diferencia(client, admin, base, db_session):  # noqa: F811
    e = crear(client, admin, base).json()  # préstamo 500, tasación 1000
    mover_fechas(db_session, e["id"], 10)
    antes = efectivo(client, admin)

    r = entregar(client, admin, e["id"])
    assert r.status_code == 200, r.text
    e = r.json()
    assert e["estado"] == "REMATE"
    assert e["liquidacion"] is None
    assert all(a["estado"] == "EN_REMATE" for a in e["articulos"])
    en = e["entrega"]
    # 500 de capital + 15 días mínimos de interés (10% mensual) = 525, sin mora
    assert Decimal(en["deuda"]) == Decimal("525.00")
    assert Decimal(en["interes"]) == Decimal("25.00") and Decimal(en["mora"]) == 0
    assert Decimal(en["diferencia"]) == 0 and en["gasto_id"] is None
    assert en["autorizado_por"] is None  # el administrador tiene el permiso

    # No mueve la caja y los bienes entran al inventario con costo = capital
    assert efectivo(client, admin) == antes
    inv = client.get(f"{API}/inventario", headers=admin, params={"origen": "REMATE"}).json()
    assert inv["total"] == 1
    assert Decimal(inv["items"][0]["costo"]) == Decimal("500.00")
    assert inv["items"][0]["estado"] == "POR_PRECIAR"

    # Ya no se puede pagar ni entregar de nuevo
    assert entregar(client, admin, e["id"]).status_code == 409
    assert client.post(f"{API}/empenos/{e['id']}/pagos", headers=admin, json={}).status_code == 409

    r = client.get(f"{API}/empenos/{e['id']}/acta-entrega.pdf", headers=admin)
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    bitacora = client.get(f"{API}/auditoria", headers=login_dev(client), params={"accion": "ENTREGA_VOLUNTARIA"}).json()
    assert bitacora["total"] == 1


def test_entrega_con_diferencia_se_registra_como_gasto(client, admin, base):  # noqa: F811
    e = crear(client, admin, base).json()  # deuda hoy 525 (interés mínimo), tasación 1000 → máximo 475
    antes = efectivo(client, admin)

    r = entregar(client, admin, e["id"], diferencia="475.01")
    assert r.status_code == 400 and "475.00" in r.json()["detail"]
    # Por Yape exige número de operación, como cualquier pago
    assert entregar(client, admin, e["id"], diferencia="100", metodo_pago="YAPE").status_code == 400

    r = entregar(client, admin, e["id"], diferencia="200.00")
    assert r.status_code == 200, r.text
    en = r.json()["entrega"]
    assert Decimal(en["diferencia"]) == Decimal("200.00") and en["metodo_pago"] == "EFECTIVO"

    # Sale de la caja y queda como gasto de la categoría "Entrega voluntaria"
    assert efectivo(client, admin) == antes - Decimal("200.00")
    gastos = client.get(f"{API}/gastos", headers=admin, params={"categoria": "Entrega voluntaria"}).json()
    assert gastos["total"] == 1
    g = gastos["items"][0]
    assert g["id"] == en["gasto_id"] and Decimal(g["monto"]) == Decimal("200.00")
    assert e["codigo"] in g["descripcion"]
    hoy = date.today().isoformat()
    resultado = client.get(f"{API}/reportes/resultado", headers=admin, params={"desde": hoy, "hasta": hoy}).json()
    assert Decimal(resultado["gastos"]["Entrega voluntaria"]) == Decimal("200.00")

    r = client.get(f"{API}/empenos/{e['id']}/acta-entrega.pdf", headers=admin)
    assert r.status_code == 200 and r.content.startswith(b"%PDF")


def test_entrega_sin_diferencia_si_la_deuda_supera_la_tasacion(client, admin, base, db_session):  # noqa: F811
    e = crear(client, admin, base, monto="1000.00").json()  # préstamo igual a la tasación
    assert entregar(client, admin, e["id"], diferencia="0.01").status_code == 400
    assert entregar(client, admin, e["id"]).status_code == 200


def test_entrega_requiere_permiso_o_supervisor(client, admin, base):  # noqa: F811
    e = crear(client, admin, base).json()
    cajero = crear_usuario(client, admin, "cajero_ev", {"empenos.ver", "empenos.pagar", "caja.operar"})

    r = entregar(client, cajero, e["id"])
    assert r.status_code == 403

    # Clave de un supervisor con el permiso
    r = entregar(client, cajero, e["id"], autorizacion=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["entrega"]["autorizado_por"]["username"] == settings.ADMIN_USERNAME


def test_entrega_con_autorizacion_remota_ligada_al_monto(client, admin, base):  # noqa: F811
    e = crear(client, admin, base).json()
    cajero = crear_usuario(client, admin, "cajero_ev2", {"empenos.ver", "empenos.pagar", "caja.operar"})
    assert client.post(f"{API}/caja/abrir", headers=cajero, json={"monto_apertura": "500"}).status_code == 201

    s = client.post(f"{API}/autorizaciones", headers=cajero, json={
        "operacion": "EMPENO_ENTREGA", "referencia_id": e["id"], "monto": "100.00",
        "descripcion": "Entrega voluntaria con diferencia"}).json()
    assert client.post(f"{API}/autorizaciones/{s['id']}/aprobar", headers=admin, json={}).status_code == 200

    # La autorización vale solo para ese monto
    aut = {"solicitud_id": s["id"]}
    assert entregar(client, cajero, e["id"], diferencia="150.00", autorizacion=aut).status_code == 403
    r = entregar(client, cajero, e["id"], diferencia="100.00", autorizacion=aut)
    assert r.status_code == 200, r.text
    assert efectivo(client, cajero) == Decimal("400.00")  # la diferencia sale de la caja de quien la registra
