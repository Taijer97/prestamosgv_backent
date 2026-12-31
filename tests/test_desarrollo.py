from tests.conftest import API, PIN_PRUEBA, dni_de, login


def test_ajustes_de_desarrollador(client, dev):
    r = client.get(f"{API}/desarrollo", headers=dev).json()
    assert r == {"apartados": {}, "aviso_activo": False, "aviso_texto": None, "aviso_nivel": "info"}

    r = client.put(f"{API}/desarrollo", headers=dev, json={
        "apartados": {"/reportes": {"habilitado": False, "marcador": "DESARROLLO"},
                      "/comprobantes": {"habilitado": True, "marcador": "NUEVO"},
                      "/caja": {"habilitado": True, "marcador": None},  # por defecto: no se guarda
                      "config.impresion": {"habilitado": False}},
        "aviso_activo": True, "aviso_texto": "  Mantenimiento hoy a las 10 pm  ", "aviso_nivel": "alerta"})
    assert r.status_code == 200, r.text
    r = r.json()
    assert set(r["apartados"]) == {"/reportes", "/comprobantes", "config.impresion"}
    assert r["apartados"]["/reportes"] == {"habilitado": False, "marcador": "DESARROLLO"}
    assert r["aviso_texto"] == "Mantenimiento hoy a las 10 pm" and r["aviso_activo"]

    # Marcador o clave no válidos
    assert client.put(f"{API}/desarrollo", headers=dev, json={
        "apartados": {"/caja": {"marcador": "OTRO"}}}).status_code == 422
    assert client.put(f"{API}/desarrollo", headers=dev, json={
        "apartados": {"<script>": {"habilitado": False}}}).status_code == 422
    # Un aviso sin texto no queda activo
    r = client.put(f"{API}/desarrollo", headers=dev, json={"apartados": {}, "aviso_activo": True,
                                                               "aviso_texto": "   "}).json()
    assert r["aviso_activo"] is False and r["apartados"] == {}

    auditoria = client.get(f"{API}/auditoria", headers=dev, params={"entidad": "ajustes_desarrollo"}).json()
    assert auditoria["total"] >= 2


def test_solo_el_desarrollador_cambia_los_ajustes(client, admin, dev):
    rol = client.post(f"{API}/roles", headers=admin, json={"nombre": "Cajero", "permiso_ids": []}).json()
    r = client.post(f"{API}/usuarios", headers=admin, json={
        "username": "cajero1", "nombre_completo": "Caja Uno", "dni": dni_de("cajero1"), "pin": PIN_PRUEBA,
        "rol_id": rol["id"], "sucursal_id": 1})
    assert r.status_code in (200, 201), r.text
    cajero = login(client, "cajero1")
    assert client.get(f"{API}/desarrollo", headers=cajero).status_code == 200  # el menú lo necesita
    assert client.put(f"{API}/desarrollo", headers=cajero, json={"apartados": {}}).status_code == 403
    # Ni el Administrador: el apartado Desarrollador y la auditoría son exclusivos del rol Desarrollador
    assert client.put(f"{API}/desarrollo", headers=admin, json={"apartados": {}}).status_code == 403
    assert client.get(f"{API}/auditoria", headers=admin).status_code == 403
    yo_admin = client.get(f"{API}/auth/me", headers=admin).json()
    assert "desarrollador.gestionar" not in yo_admin["permisos"] and "auditoria.ver" not in yo_admin["permisos"]
    assert "usuarios.editar" in yo_admin["permisos"] and not yo_admin["es_desarrollador"]
    yo_dev = client.get(f"{API}/auth/me", headers=dev).json()
    assert yo_dev["es_desarrollador"] and {"desarrollador.gestionar", "auditoria.ver", "usuarios.editar"} <= set(yo_dev["permisos"])


def test_rol_desarrollador_protegido(client, admin, dev):
    roles = client.get(f"{API}/roles", headers=admin).json()
    rol_dev = next(r for r in roles if r["es_desarrollador"])
    assert rol_dev["nombre"] == "Desarrollador" and rol_dev["es_sistema"]
    # No se edita ni se elimina, ni siquiera por un desarrollador
    for quien in (admin, dev):
        assert client.put(f"{API}/roles/{rol_dev['id']}", headers=quien, json={"nombre": "Otro", "permiso_ids": []}).status_code == 400
        assert client.delete(f"{API}/roles/{rol_dev['id']}", headers=quien).status_code == 400
    # Sus permisos exclusivos no se ofrecen ni se asignan a otros roles
    catalogo = client.get(f"{API}/permisos/catalogo", headers=admin).json()
    assert not {"desarrollador", "auditoria"} & {m["modulo"] for m in catalogo}
    ids = {p["codigo"]: p["id"] for m in client.get(f"{API}/permisos/catalogo", headers=dev).json() for p in m["acciones"]}
    assert "auditoria.ver" not in ids
    usuarios = client.get(f"{API}/usuarios", headers=dev, params={"q": "Desarrollador"}).json()["items"]
    yo_dev = usuarios[0]
    assert yo_dev["rol"]["es_desarrollador"]

    # El Administrador no asigna el rol ni administra a sus usuarios
    datos = {"username": "dev2", "nombre_completo": "Dev Dos", "dni": dni_de("dev2"), "pin": PIN_PRUEBA,
             "rol_id": rol_dev["id"], "sucursal_id": 1}
    assert client.post(f"{API}/usuarios", headers=admin, json=datos).status_code == 403
    assert client.post(f"{API}/usuarios/{yo_dev['id']}/pin", headers=admin, json={"pin": "246813"}).status_code == 403
    assert client.post(f"{API}/usuarios/{yo_dev['id']}/desbloquear", headers=admin).status_code == 403
    assert client.delete(f"{API}/usuarios/{yo_dev['id']}", headers=admin).status_code == 403
    rol_admin = next(r for r in roles if r["es_sistema"] and not r["es_desarrollador"])
    cambio = {"dni": yo_dev["dni"], "nombre_completo": "Desarrollador del sistema", "rol_id": rol_admin["id"],
              "sucursal_id": 1, "sede_ids": [], "activo": True}
    assert client.put(f"{API}/usuarios/{yo_dev['id']}", headers=admin, json=cambio).status_code == 403

    # Un desarrollador sí lo asigna; el último desarrollador activo no puede dejar de serlo
    r = client.post(f"{API}/usuarios", headers=dev, json=datos)
    assert r.status_code == 201, r.text
    dev2 = r.json()
    otro_rol = rol_admin
    sin_dev = {"dni": dev2["dni"], "nombre_completo": "Dev Dos", "rol_id": otro_rol["id"], "sucursal_id": 1,
               "sede_ids": [], "activo": True}
    assert client.put(f"{API}/usuarios/{dev2['id']}", headers=dev, json=sin_dev).status_code == 200
    propio = {**sin_dev, "dni": yo_dev["dni"], "nombre_completo": yo_dev["nombre_completo"]}
    r = client.put(f"{API}/usuarios/{yo_dev['id']}", headers=dev, json=propio)
    assert r.status_code == 400 and "desarrollador" in r.json()["detail"]


def test_eliminar_usuario_definitivo(client, admin, dev):
    roles = client.get(f"{API}/roles", headers=admin).json()
    rol_admin = next(r for r in roles if r["es_sistema"] and not r["es_desarrollador"])
    datos = {"username": "borrable", "nombre_completo": "Usuario Borrable", "dni": dni_de("borrable"),
             "pin": PIN_PRUEBA, "rol_id": rol_admin["id"], "sucursal_id": 1, "sede_ids": [1]}
    r = client.post(f"{API}/usuarios", headers=admin, json=datos)
    assert r.status_code == 201, r.text
    borrable = r.json()
    login(client, "borrable")  # sus ingresos no cuentan como operaciones

    # El administrador no borra definitivamente, ni siquiera a un usuario sin operaciones
    assert client.delete(f"{API}/usuarios/{borrable['id']}/definitivo", headers=admin).status_code == 403
    # Quien ya registró operaciones (el admin creó un usuario) solo se puede desactivar
    yo_admin = client.get(f"{API}/auth/me", headers=admin).json()
    r = client.delete(f"{API}/usuarios/{yo_admin['id']}/definitivo", headers=dev)
    assert r.status_code == 409 and "desactívelo" in r.json()["detail"]
    # El desarrollador no se borra a sí mismo
    yo_dev = client.get(f"{API}/auth/me", headers=dev).json()
    assert client.delete(f"{API}/usuarios/{yo_dev['id']}/definitivo", headers=dev).status_code == 400

    r = client.delete(f"{API}/usuarios/{borrable['id']}/definitivo", headers=dev)
    assert r.status_code == 200, r.text
    assert client.get(f"{API}/usuarios/{borrable['id']}", headers=dev).status_code == 404
    # Queda constancia en auditoría y el DNI se puede volver a usar
    eventos = client.get(f"{API}/auditoria", headers=dev, params={"accion": "ELIMINAR"}).json()["items"]
    assert any("borrable" in (e["descripcion"] or "") for e in eventos)
    assert client.post(f"{API}/usuarios", headers=admin, json=datos).status_code == 201
