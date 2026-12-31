from app.core.config import settings
from tests.conftest import ADMIN, API, PIN_PRUEBA, dni_de, login


def test_login_y_me(client, admin):
    r = client.get(f"{API}/auth/me", headers=admin)
    assert r.status_code == 200
    datos = r.json()
    assert datos["es_admin"] is True
    assert datos["debe_cambiar_password"] is True
    assert "clientes.crear" in datos["permisos"]


def test_login_con_dni_y_pin_y_bloqueo_a_los_3_intentos(client):
    malo = {"dni": settings.ADMIN_DNI, "pin": "975318"}
    r = client.post(f"{API}/auth/login", json=malo)
    assert r.status_code == 401 and "2 intentos" in r.json()["detail"]
    r = client.post(f"{API}/auth/login", json=malo)
    assert r.status_code == 401 and "1 intento" in r.json()["detail"]
    r = client.post(f"{API}/auth/login", json=malo)
    assert r.status_code == 423 and "bloqueada" in r.json()["detail"]
    # Bloqueada aunque ahora el PIN sea correcto
    assert client.post(f"{API}/auth/login", json=ADMIN).status_code == 423


def test_dni_inexistente_se_comporta_igual(client):
    """No se puede averiguar qué DNI tienen cuenta: mismos mensajes y mismo bloqueo."""
    otro = {"dni": "87654321", "pin": "975318"}
    respuestas = [client.post(f"{API}/auth/login", json=otro) for _ in range(4)]
    assert [r.status_code for r in respuestas] == [401, 401, 423, 423]
    assert "2 intentos" in respuestas[0].json()["detail"]


def test_formato_de_dni_y_pin(client):
    assert client.post(f"{API}/auth/login", json={"dni": "abc", "pin": "12"}).status_code == 401
    assert client.post(f"{API}/auth/login", json={"dni": settings.ADMIN_DNI}).status_code == 422


def test_sin_token(client):
    assert client.get(f"{API}/clientes").status_code == 401


def test_cambiar_pin_invalida_token_anterior(client, admin):
    def cambiar(nuevo, actual=settings.ADMIN_PIN):
        return client.post(f"{API}/auth/cambiar-pin", headers=admin, json={"pin_actual": actual, "pin_nuevo": nuevo})

    # PIN obvios o mal formados
    for malo in ("123456", "111111", "12345", "1234567", "abcdef", "121212", settings.ADMIN_DNI[:6]):
        assert cambiar(malo).status_code in (400, 422), malo
    assert cambiar("907153", actual="000001").status_code == 400

    r = cambiar("907153")
    assert r.status_code == 200
    assert client.get(f"{API}/auth/me", headers=admin).status_code == 401
    nuevo = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert client.get(f"{API}/auth/me", headers=nuevo).json()["debe_cambiar_password"] is False
    assert client.post(f"{API}/auth/login", json={"dni": settings.ADMIN_DNI, "pin": "907153"}).status_code == 200


def test_administrador_desbloquea_y_restablece_pin(client, admin):
    rol = _crear_rol(client, admin, "Cajero", {"clientes.ver"})
    u = _crear_usuario(client, admin, "cajero3", rol["id"])
    malo = {"dni": dni_de("cajero3"), "pin": "975318"}
    for _ in range(3):
        client.post(f"{API}/auth/login", json=malo)
    assert client.get(f"{API}/usuarios/{u['id']}", headers=admin).json()["bloqueado_hasta"] is not None
    assert client.post(f"{API}/usuarios/{u['id']}/desbloquear", headers=admin).status_code == 200
    login(client, "cajero3")

    assert client.post(f"{API}/usuarios/{u['id']}/pin", headers=admin, json={"pin": "123456"}).status_code == 422
    assert client.post(f"{API}/usuarios/{u['id']}/pin", headers=admin, json={"pin": "604827"}).status_code == 200
    login(client, "cajero3", "604827")


def test_dni_unico_por_usuario(client, admin):
    rol = _crear_rol(client, admin, "Cajero", {"clientes.ver"})
    _crear_usuario(client, admin, "cajero4", rol["id"])
    r = client.post(f"{API}/usuarios", headers=admin, json={
        "username": "cajero5", "dni": dni_de("cajero4"), "nombre_completo": "Otro", "pin": PIN_PRUEBA,
        "rol_id": rol["id"], "sucursal_id": 1})
    assert r.status_code == 409
    r = client.post(f"{API}/usuarios", headers=admin, json={
        "username": "cajero5", "dni": "1234", "nombre_completo": "Otro", "pin": PIN_PRUEBA, "rol_id": rol["id"]})
    assert r.status_code == 422


def _crear_rol(client, admin, nombre, codigos):
    catalogo = client.get(f"{API}/permisos/catalogo", headers=admin).json()
    ids = [a["id"] for m in catalogo for a in m["acciones"] if a["codigo"] in codigos]
    r = client.post(f"{API}/roles", headers=admin, json={"nombre": nombre, "permiso_ids": ids})
    assert r.status_code == 201, r.text
    return r.json()


def _crear_usuario(client, admin, username, rol_id):
    r = client.post(
        f"{API}/usuarios",
        headers=admin,
        json={"username": username, "dni": dni_de(username), "nombre_completo": "Cajero Uno", "pin": PIN_PRUEBA, "rol_id": rol_id,
              "sucursal_id": 1},
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_permisos_por_rol(client, admin):
    rol = _crear_rol(client, admin, "Cajero", {"clientes.ver", "clientes.crear"})
    assert len(rol["permiso_ids"]) == 2
    _crear_usuario(client, admin, "cajero1", rol["id"])
    cajero = login(client, "cajero1")

    assert client.get(f"{API}/clientes", headers=cajero).status_code == 200
    assert client.get(f"{API}/usuarios", headers=cajero).status_code == 403
    assert client.get(f"{API}/auditoria", headers=cajero).status_code == 403

    # Quitar permisos al rol se refleja de inmediato
    r = client.put(f"{API}/roles/{rol['id']}", headers=admin, json={"nombre": "Cajero", "permiso_ids": []})
    assert r.status_code == 200
    assert client.get(f"{API}/clientes", headers=cajero).status_code == 403


def test_rol_administrador_protegido(client, admin):
    roles = client.get(f"{API}/roles", headers=admin).json()
    admin_rol = next(r for r in roles if r["es_sistema"])
    assert client.put(f"{API}/roles/{admin_rol['id']}", headers=admin,
                      json={"nombre": "Otro nombre", "permiso_ids": []}).status_code == 400
    assert client.delete(f"{API}/roles/{admin_rol['id']}", headers=admin).status_code == 400


def test_rol_con_usuarios_no_se_elimina(client, admin):
    rol = _crear_rol(client, admin, "Valuador", {"clientes.ver"})
    _crear_usuario(client, admin, "valuador1", rol["id"])
    assert client.delete(f"{API}/roles/{rol['id']}", headers=admin).status_code == 409


def test_no_desactivar_ultimo_admin(client, admin):
    assert client.delete(f"{API}/usuarios/1", headers=admin).status_code == 400


def test_usuario_desactivado_pierde_sesion(client, admin):
    rol = _crear_rol(client, admin, "Cajero", {"clientes.ver"})
    u = _crear_usuario(client, admin, "cajero2", rol["id"])
    cajero = login(client, "cajero2")
    assert client.delete(f"{API}/usuarios/{u['id']}", headers=admin).status_code == 200
    assert client.get(f"{API}/clientes", headers=cajero).status_code == 401


def test_seed_asigna_dni_y_pin_al_administrador_antiguo(client, db_session):
    """Bases anteriores al cambio: el administrador sin DNI recibe ADMIN_DNI y ADMIN_PIN al correr el seed."""
    from app.models import Usuario
    from app.seed import ejecutar

    with db_session() as s:
        u = s.get(Usuario, 1)
        u.dni = None
        u.debe_cambiar_password = False
        s.commit()
    assert client.post(f"{API}/auth/login", json=ADMIN).status_code == 401
    with db_session() as s:
        ejecutar(s)
        u = s.get(Usuario, 1)
        assert u.dni == settings.ADMIN_DNI and u.debe_cambiar_password
    assert client.post(f"{API}/auth/login", json=ADMIN).status_code == 200


def test_fallos_del_supervisor_cuentan_para_su_bloqueo(client, admin):
    from tests.test_empenos import CLIENTE, articulo

    rol = _crear_rol(client, admin, "Cajero", {"empenos.ver", "empenos.crear", "empenos.pagar", "caja.operar",
                                               "clientes.ver"})
    _crear_usuario(client, admin, "cajero6", rol["id"])
    cajero = login(client, "cajero6")
    cliente = client.post(f"{API}/clientes", headers=admin, json=CLIENTE).json()
    client.post(f"{API}/caja/abrir", headers=cajero, json={"monto_apertura": "1000"})
    e = client.post(f"{API}/empenos", headers=cajero, json={
        "cliente_id": cliente["id"], "articulos": [articulo()], "monto_prestamo": "300"}).json()

    pago = {"descuento": "1", "motivo_descuento": "Prueba",
            "autorizacion": {"dni": settings.ADMIN_DNI, "pin": "975318"}}
    codigos = [client.post(f"{API}/empenos/{e['id']}/pagos", headers=cajero, json=pago).status_code for _ in range(3)]
    assert codigos == [403, 403, 423]
    # El supervisor quedó bloqueado también para entrar al sistema
    assert client.post(f"{API}/auth/login", json=ADMIN).status_code == 423


def test_tutorial_de_bienvenida(client, admin):
    assert client.get(f"{API}/auth/me", headers=admin).json()["tutorial_pendiente"] is True
    r = client.post(f"{API}/auth/tutorial", headers=admin)
    assert r.status_code == 200 and r.json()["tutorial_pendiente"] is False
    assert client.post(f"{API}/auth/tutorial", headers=admin).json()["tutorial_pendiente"] is False
    assert client.get(f"{API}/auth/me", headers=admin).json()["tutorial_pendiente"] is False
    assert client.post(f"{API}/auth/tutorial").status_code == 401
