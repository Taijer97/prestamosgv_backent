"""WebSocket en vivo, avisos, autorización remota de supervisor y Redis (con fakeredis)."""

import time
from decimal import Decimal

import fakeredis
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.api import tiempo_real as api_ws
from app.core import redis as conexion
from app.core.config import settings
from app.core.database import get_db
from app.main import app
from app.services import almacen
from app.services.tiempo_real import CANAL
from tests.conftest import ADMIN, API, PIN_PRUEBA, dni_de, login, login_dev
from tests.test_comercial import CLIENTE, comprar


@pytest.fixture(autouse=True)
def ping_rapido(monkeypatch):
    # Pings frecuentes: las esperas de los tests nunca quedan colgadas más de unos segundos
    monkeypatch.setattr(api_ws, "SEGUNDOS_PING", 0.2)


def token(headers: dict) -> str:
    return headers["Authorization"].split(" ", 1)[1]


def conectar(client, headers):
    ws = client.websocket_connect(f"{API}/ws")
    s = ws.__enter__()
    s.send_json({"tipo": "auth", "token": token(headers)})
    assert s.receive_json()["tipo"] == "listo"
    return ws, s


def esperar(s, tipo, max_mensajes=60, condicion=lambda e: True):
    for _ in range(max_mensajes):
        e = s.receive_json()
        if e["tipo"] == tipo and condicion(e):
            return e
    raise AssertionError(f"No llegó el evento {tipo}")


def crear_usuario(client, admin, username, permisos: set[str]):
    catalogo = client.get(f"{API}/permisos/catalogo", headers=admin).json()
    ids = [a["id"] for m in catalogo for a in m["acciones"] if a["codigo"] in permisos]
    rol = client.post(f"{API}/roles", headers=admin, json={"nombre": f"Rol {username}", "permiso_ids": ids}).json()
    r = client.post(f"{API}/usuarios", headers=admin, json={"username": username, "dni": dni_de(username), "nombre_completo": username.title(),
                    "pin": PIN_PRUEBA, "rol_id": rol["id"], "sucursal_id": 1})
    assert r.status_code == 201, r.text
    return login(client, username)


def test_ws_exige_sesion(client):
    with client.websocket_connect(f"{API}/ws") as s:
        s.send_json({"tipo": "auth", "token": "token-falso"})
        with pytest.raises(WebSocketDisconnect) as e:
            s.receive_json()
    assert e.value.code == 4401


def test_ws_avisa_cambios(client, admin):
    ws, s = conectar(client, admin)
    try:
        client.post(f"{API}/clientes", headers=admin, json=CLIENTE)
        e = esperar(s, "cambio", condicion=lambda e: "clientes" in e["recursos"])
        assert "destino" not in e
    finally:
        ws.__exit__(None, None, None)


def test_ws_se_cierra_si_la_sesion_se_invalida(client, admin):
    ws, s = conectar(client, admin)
    try:
        r = client.post(f"{API}/auth/cambiar-pin", headers=admin, json={
            "pin_actual": settings.ADMIN_PIN, "pin_nuevo": "907153"})
        assert r.status_code == 200, r.text
        with pytest.raises(WebSocketDisconnect) as e:
            esperar(s, "nunca")
        assert e.value.code == 4401
    finally:
        ws.__exit__(None, None, None)


def test_aviso_de_solicitud_de_prestamo(client, admin):
    asesor = crear_usuario(client, admin, "asesor1", {"prestamos.ver", "prestamos.crear", "clientes.ver"})
    cliente = client.post(f"{API}/clientes", headers=admin, json=CLIENTE).json()
    producto = next(p for p in client.get(f"{API}/productos-prestamo", headers=admin).json() if not p["requiere_aval"])
    ws, s = conectar(client, admin)
    ws2, s2 = conectar(client, asesor)
    try:
        r = client.post(f"{API}/prestamos", headers=asesor, json={
            "cliente_id": cliente["id"], "producto_id": producto["id"], "monto": producto["monto_minimo"],
            "numero_cuotas": 1, "frecuencia": producto["frecuencias"][0]})
        assert r.status_code == 201, r.text
        e = esperar(s, "aviso")
        assert e["titulo"] == "Nueva solicitud de préstamo" and e["enlace"] == f"/prestamos/{r.json()['id']}"
        # El asesor (quien la registró) no recibe su propio aviso, pero sí el de la aprobación
        client.post(f"{API}/prestamos/{r.json()['id']}/aprobar", headers=admin, json={})
        e2 = esperar(s2, "aviso")
        assert e2["titulo"] == "Préstamo aprobado"
    finally:
        ws2.__exit__(None, None, None)
        ws.__exit__(None, None, None)


def test_autorizacion_remota_de_supervisor(client, admin):
    base = {"cliente": client.post(f"{API}/clientes", headers=admin, json=CLIENTE).json()}
    client.post(f"{API}/caja/abrir", headers=admin, json={"monto_apertura": "3000"})
    prod = comprar(client, admin, base)["productos"][0]  # lista 300, mínimo 200
    vendedor = crear_usuario(client, admin, "vende1", {"ventas.crear", "caja.operar"})
    client.post(f"{API}/caja/abrir", headers=vendedor, json={"monto_apertura": "0"})

    ws_sup, sup = conectar(client, admin)
    ws_ven, ven = conectar(client, vendedor)
    try:
        # El supervisor no puede pedirse autorización a sí mismo (ya tiene el permiso)
        assert client.post(f"{API}/autorizaciones", headers=admin, json={
            "operacion": "VENTA", "monto": "150", "descripcion": "x" * 5}).status_code == 400

        r = client.post(f"{API}/autorizaciones", headers=vendedor, json={
            "operacion": "VENTA", "monto": "150.00", "descripcion": "Celular Samsung A54 a S/ 150"})
        assert r.status_code == 201, r.text
        sol = r.json()
        llegada = esperar(sup, "autorizacion_solicitada")
        assert llegada["solicitud"]["id"] == sol["id"] and llegada["solicitud"]["solicitante"]["nombre"] == "Vende1"
        assert [p["id"] for p in client.get(f"{API}/autorizaciones/pendientes", headers=admin).json()] == [sol["id"]]

        linea = {"lineas": [{"producto_id": prod["id"], "precio": "150"}], "autorizacion": {"solicitud_id": sol["id"]}}
        assert client.post(f"{API}/ventas", headers=vendedor, json=linea).status_code == 403  # aún no aprobada
        # El vendedor no puede aprobar su propia solicitud
        assert client.post(f"{API}/autorizaciones/{sol['id']}/aprobar", headers=vendedor, json={}).status_code == 403

        assert client.post(f"{API}/autorizaciones/{sol['id']}/aprobar", headers=admin, json={}).json()["estado"] == "APROBADA"
        assert esperar(ven, "autorizacion_resuelta")["solicitud"]["estado"] == "APROBADA"
        assert client.post(f"{API}/autorizaciones/{sol['id']}/rechazar", headers=admin, json={}).status_code == 409

        # Ligada al monto: con otro precio no sirve
        otro = {**linea, "lineas": [{"producto_id": prod["id"], "precio": "120"}]}
        assert client.post(f"{API}/ventas", headers=vendedor, json=otro).status_code == 403
        r = client.post(f"{API}/ventas", headers=vendedor, json=linea)
        assert r.status_code == 201, r.text
        assert r.json()["autorizado_por"]["username"] == "admin"
        # Un solo uso
        assert client.post(f"{API}/ventas", headers=vendedor, json=linea).status_code in (403, 409)
    finally:
        ws_ven.__exit__(None, None, None)
        ws_sup.__exit__(None, None, None)

    bitacora = client.get(f"{API}/auditoria", headers=login_dev(client), params={"accion": "AUTORIZACION_REMOTA"}).json()
    assert bitacora["total"] == 1


def test_autorizacion_se_libera_si_la_operacion_falla(client, admin):
    base = {"cliente": client.post(f"{API}/clientes", headers=admin, json=CLIENTE).json()}
    client.post(f"{API}/caja/abrir", headers=admin, json={"monto_apertura": "3000"})
    prod = comprar(client, admin, base)["productos"][0]  # lista 300, mínimo 200
    vendedor = crear_usuario(client, admin, "vende2", {"apartados.crear", "caja.operar"})
    client.post(f"{API}/caja/abrir", headers=vendedor, json={"monto_apertura": "0"})
    sol = client.post(f"{API}/autorizaciones", headers=vendedor, json={
        "operacion": "VENTA", "monto": "150", "descripcion": "Apartado con precio especial"}).json()
    client.post(f"{API}/autorizaciones/{sol['id']}/aprobar", headers=admin, json={})
    datos = {"cliente_id": base["cliente"]["id"], "lineas": [{"producto_id": prod["id"], "precio": "150"}],
             "autorizacion": {"solicitud_id": sol["id"]}}
    # Falla DESPUÉS de validar la autorización (pago inicial menor al 20 %): la autorización no se gasta
    r = client.post(f"{API}/apartados", headers=vendedor, json={**datos, "pago_inicial": "1"})
    assert r.status_code == 400 and "pago inicial" in r.json()["detail"]
    r = client.post(f"{API}/apartados", headers=vendedor, json={**datos, "pago_inicial": "50"})
    assert r.status_code == 201, r.text


def test_limite_de_login_por_ip(client, monkeypatch):
    monkeypatch.setattr(settings, "MAX_FALLOS_LOGIN_IP", 3)
    for i in range(3):
        r = client.post(f"{API}/auth/login", json={"dni": f"9999000{i}", "pin": "907153"})
        assert r.status_code == 401
    r = client.post(f"{API}/auth/login", json=ADMIN)
    assert r.status_code == 429


def test_cache_de_parametros_se_invalida(client, admin, db_session):
    from app.models import Parametro
    from app.services import parametros

    with db_session() as s:
        assert parametros.valor(s, "igv_porcentaje", "0") == "18"
        assert almacen.obtener_json(parametros.CLAVE) is not None
    client.put(f"{API}/configuracion/parametros", headers=admin, json={"igv_porcentaje": "10"})
    with db_session() as s:
        assert parametros.valor(s, "igv_porcentaje", "0") == "10.00" or parametros.valor(s, "igv_porcentaje", "0") == "10"
        s.get(Parametro, "igv_porcentaje").valor = "18"
        s.commit()  # un cambio directo en la BD también invalida la caché
        assert parametros.valor(s, "igv_porcentaje", "0") == "18"


# ---------------------------------------------------------------- con Redis (fakeredis)
@pytest.fixture()
def cliente_redis(db_session):
    servidor = fakeredis.FakeServer()
    sincrono = fakeredis.FakeRedis(server=servidor, decode_responses=True)
    conexion.configurar(sincrono, lambda: fakeredis.FakeAsyncRedis(server=servidor, decode_responses=True))

    def _get_db():
        with db_session() as s:
            yield s

    app.dependency_overrides[get_db] = _get_db
    almacen.limpiar_memoria()
    try:
        with TestClient(app) as c:
            for _ in range(100):  # espera a que el hub se suscriba al canal
                if sincrono.pubsub_numsub(CANAL)[0][1]:
                    break
                time.sleep(0.02)
            yield c, sincrono
    finally:
        app.dependency_overrides.clear()
        conexion.configurar(None, None)


def test_eventos_y_almacen_por_redis(cliente_redis, db_session):
    from app.services import parametros

    client, r = cliente_redis
    admin = login(client)
    ws, s = conectar(client, admin)
    try:
        client.post(f"{API}/clientes", headers=admin, json=CLIENTE)
        assert "clientes" in esperar(s, "cambio", condicion=lambda e: "clientes" in e["recursos"])["recursos"]
        # Un evento publicado por otro proceso (p. ej. el worker) llega por el canal de Redis
        r.publish(CANAL, '{"tipo": "aviso", "titulo": "Desde el worker", "mensaje": "ok", "destino": {}}')
        assert esperar(s, "aviso")["titulo"] == "Desde el worker"
    finally:
        ws.__exit__(None, None, None)
    # La caché de parámetros vive en Redis
    with db_session() as sesion:
        assert parametros.valor(sesion, "igv_porcentaje", "0") == "18"
    assert r.get("gyv:cache:parametros") is not None and r.ttl("gyv:cache:parametros") > 0
    # Límite de login por IP compartido entre procesos
    client.post(f"{API}/auth/login", json={"dni": "99990000", "pin": "907153"})
    assert [k for k in r.keys("gyv:login:ip:*")] and Decimal(r.ttl(r.keys("gyv:login:ip:*")[0])) > 0
