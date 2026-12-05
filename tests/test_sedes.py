"""Varias sedes: cada sede ve y opera solo sus datos; quien tiene varias elige con la cabecera X-Sede."""

from decimal import Decimal

import pytest

from tests.conftest import API, PIN_PRUEBA, dni_de, login
from tests.test_empenos import CLIENTE, articulo


def en(headers: dict, sede) -> dict:
    return {**headers, "X-Sede": str(sede)}


def crear_rol(client, admin, nombre, permisos: set[str]) -> int:
    catalogo = client.get(f"{API}/permisos/catalogo", headers=admin).json()
    ids = [a["id"] for m in catalogo for a in m["acciones"] if a["codigo"] in permisos]
    return client.post(f"{API}/roles", headers=admin, json={"nombre": nombre, "permiso_ids": ids}).json()["id"]


def crear_usuario(client, admin, username, rol_id, principal, otras=()):
    r = client.post(f"{API}/usuarios", headers=admin, json={
        "username": username, "dni": dni_de(username), "nombre_completo": username.title(), "pin": PIN_PRUEBA,
        "rol_id": rol_id, "sucursal_id": principal, "sede_ids": list(otras)})
    assert r.status_code == 201, r.text
    return r.json()


OPERADOR = {"empenos.ver", "empenos.crear", "empenos.pagar", "caja.operar", "clientes.ver", "clientes.crear",
            "reportes.ver"}


@pytest.fixture()
def sedes(client, admin):
    """Sede 1 (principal) y sede 2 (Norte); un cajero solo de la 1 y un encargado de ambas."""
    norte = client.post(f"{API}/sucursales", headers=admin, json={"codigo": "NORTE", "nombre": "Sede Norte"})
    assert norte.status_code == 201, norte.text
    norte = norte.json()["id"]
    rol = crear_rol(client, admin, "Operador", OPERADOR)
    crear_usuario(client, admin, "cajero_uno", rol, 1)
    crear_usuario(client, admin, "encargado", rol, 1, otras=[norte])
    cliente = client.post(f"{API}/clientes", headers=admin, json=CLIENTE).json()
    cat = client.post(f"{API}/categorias", headers=admin, json={
        "nombre": "Prueba", "porcentaje_prestamo": "50", "tasa_interes_mensual": "10", "plazo_dias": 30,
        "dias_gracia": 15, "tasa_mora_diaria": "0.5", "dias_minimos_cobro": 15}).json()
    return {"norte": norte, "cajero": login(client, "cajero_uno"), "encargado": login(client, "encargado"),
            "cliente": cliente["id"], "cat": cat["id"]}


def empenar(client, headers, s, monto="300.00"):
    return client.post(f"{API}/empenos", headers=headers, json={
        "cliente_id": s["cliente"], "articulos": [articulo(s["cat"])], "monto_prestamo": monto})


def test_sesion_informa_sedes_disponibles(client, admin, sedes):
    yo = client.get(f"{API}/auth/me", headers=sedes["encargado"]).json()
    assert {s["id"] for s in yo["sedes"]} == {1, sedes["norte"]}
    assert yo["todas_las_sedes"] is False
    yo = client.get(f"{API}/auth/me", headers=sedes["cajero"]).json()
    assert [s["id"] for s in yo["sedes"]] == [1]
    # El administrador puede trabajar en cualquier sede y ver el consolidado
    yo = client.get(f"{API}/auth/me", headers=admin).json()
    assert yo["todas_las_sedes"] is True and {s["id"] for s in yo["sedes"]} == {1, sedes["norte"]}


def test_solo_se_entra_a_sedes_asignadas(client, sedes):
    r = client.get(f"{API}/empenos", headers=en(sedes["cajero"], sedes["norte"]))
    assert r.status_code == 403 and r.headers.get("X-Sede-Invalida") == "1"
    assert client.get(f"{API}/empenos", headers=en(sedes["cajero"], "todas")).status_code == 403
    assert client.get(f"{API}/empenos", headers=en(sedes["encargado"], "todas")).status_code == 403
    assert client.get(f"{API}/empenos", headers=en(sedes["encargado"], sedes["norte"])).status_code == 200


def test_cada_sede_ve_y_opera_solo_sus_datos(client, admin, sedes):
    norte, enc = sedes["norte"], sedes["encargado"]
    # El encargado abre caja en la sede Norte y empeña allí: el código usa la serie de esa sede
    assert client.post(f"{API}/caja/abrir", headers=en(enc, norte), json={"monto_apertura": "1000"}).status_code == 201
    r = empenar(client, en(enc, norte), sedes)
    assert r.status_code == 201, r.text
    e_norte = r.json()
    assert e_norte["codigo"].startswith("NORTE-")

    # El cajero (sede principal) no lo ve ni puede abrirlo
    assert client.get(f"{API}/empenos", headers=sedes["cajero"]).json()["total"] == 0
    r = client.get(f"{API}/empenos/{e_norte['id']}", headers=sedes["cajero"])
    assert r.status_code == 403 and "Sede Norte" in r.json()["detail"]
    assert client.get(f"{API}/empenos/{e_norte['id']}/contrato.pdf", headers=sedes["cajero"]).status_code == 403

    # En la sede principal el encargado tampoco lo ve; en Norte sí
    assert client.get(f"{API}/empenos", headers=en(enc, 1)).json()["total"] == 0
    assert client.get(f"{API}/empenos", headers=en(enc, norte)).json()["total"] == 1

    # Su caja es de Norte: en la principal no puede cobrar ni empeñar hasta volver o cerrarla
    r = empenar(client, en(enc, 1), sedes)
    assert r.status_code == 409 and "Sede Norte" in r.json()["detail"]
    r = client.post(f"{API}/caja/abrir", headers=en(enc, 1), json={"monto_apertura": "10"})
    assert r.status_code == 409 and "Sede Norte" in r.json()["detail"]

    # El cajero empeña en la principal
    assert client.post(f"{API}/caja/abrir", headers=sedes["cajero"], json={"monto_apertura": "1000"}).status_code == 201
    e_principal = empenar(client, sedes["cajero"], sedes, monto="200.00").json()
    assert e_principal["codigo"].startswith("PRINCIPAL-")

    # Panel y reportes por sede
    panel = client.get(f"{API}/dashboard/resumen", headers=en(enc, norte)).json()
    assert panel["empenos_activos"] == 1 and Decimal(panel["capital_colocado"]) == Decimal("300.00")
    panel = client.get(f"{API}/dashboard/resumen", headers=sedes["cajero"]).json()
    assert panel["empenos_activos"] == 1 and Decimal(panel["capital_colocado"]) == Decimal("200.00")
    cartera = client.get(f"{API}/reportes/cartera-empenos", headers=en(enc, norte)).json()
    assert cartera["totales"]["VIGENTE"]["cantidad"] == 1

    # Los clientes son comunes a todas las sedes
    assert client.get(f"{API}/clientes/{sedes['cliente']}", headers=en(enc, norte)).status_code == 200


def test_vista_de_todas_las_sedes_solo_consulta(client, admin, sedes):
    norte, enc = sedes["norte"], sedes["encargado"]
    client.post(f"{API}/caja/abrir", headers=en(enc, norte), json={"monto_apertura": "1000"})
    empenar(client, en(enc, norte), sedes)
    client.post(f"{API}/caja/abrir", headers=sedes["cajero"], json={"monto_apertura": "1000"})
    e = empenar(client, sedes["cajero"], sedes, monto="200.00").json()

    todas = en(admin, "todas")
    assert client.get(f"{API}/empenos", headers=todas).json()["total"] == 2
    panel = client.get(f"{API}/dashboard/resumen", headers=todas).json()
    assert panel["empenos_activos"] == 2 and Decimal(panel["capital_colocado"]) == Decimal("500.00")
    assert client.get(f"{API}/empenos/{e['id']}", headers=todas).status_code == 200

    # No se registran operaciones en la vista consolidada
    r = client.post(f"{API}/caja/abrir", headers=todas, json={"monto_apertura": "10"})
    assert r.status_code == 409 and "elija una sede" in r.json()["detail"]
    assert client.post(f"{API}/empenos/{e['id']}/pagos", headers=todas, json={}).status_code == 409
    # ...pero sí lo que es común a todas (clientes)
    nuevo = {**CLIENTE, "numero_documento": "45678912"}
    assert client.post(f"{API}/clientes", headers=todas, json=nuevo).status_code == 201

    # Con permiso de todas las sedes, el administrador entra a cualquiera aunque no la tenga asignada
    assert client.get(f"{API}/empenos", headers=en(admin, norte)).json()["total"] == 1


def test_usuarios_con_varias_sedes(client, admin, sedes):
    norte = sedes["norte"]
    rol = crear_rol(client, admin, "Solo ver", {"empenos.ver"})
    u = crear_usuario(client, admin, "viajero", rol, norte, otras=[1])
    assert {s["id"] for s in u["sedes"]} == {1, norte}
    datos = {"dni": u["dni"], "nombre_completo": u["nombre_completo"], "rol_id": rol, "activo": True}

    # Quitarle una sede le cierra el acceso a esa sede
    r = client.put(f"{API}/usuarios/{u['id']}", headers=admin, json={**datos, "sucursal_id": norte, "sede_ids": []})
    assert r.status_code == 200 and [s["id"] for s in r.json()["sedes"]] == [norte]
    viajero = login(client, "viajero")
    assert client.get(f"{API}/empenos", headers=en(viajero, 1)).status_code == 403
    assert client.get(f"{API}/empenos", headers=viajero).status_code == 200  # sin cabecera: su sede principal

    # Sedes adicionales sin principal, o inexistentes, no se aceptan
    r = client.put(f"{API}/usuarios/{u['id']}", headers=admin, json={**datos, "sucursal_id": None, "sede_ids": [1]})
    assert r.status_code == 400
    r = client.put(f"{API}/usuarios/{u['id']}", headers=admin, json={**datos, "sucursal_id": norte, "sede_ids": [999]})
    assert r.status_code == 400
