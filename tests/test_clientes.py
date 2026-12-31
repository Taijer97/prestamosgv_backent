from tests.conftest import API, login_dev

CLIENTE = {
    "tipo_documento": "DNI",
    "numero_documento": "45678912",
    "nombres": "Juan Carlos",
    "apellido_paterno": "Quispe",
    "apellido_materno": "Mamani",
    "fecha_nacimiento": "1990-05-10",
    "telefono": "987654321",
    "email": "",
    "distrito": "San Juan de Lurigancho",
    "referencias": [{"nombre": "María Quispe", "parentesco": "Hermana", "telefono": "912345678"}],
}

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def test_crud_cliente(client, admin):
    r = client.post(f"{API}/clientes", headers=admin, json=CLIENTE)
    assert r.status_code == 201, r.text
    c = r.json()
    assert c["nombre_completo"] == "Juan Carlos Quispe Mamani"
    assert c["email"] is None
    assert len(c["referencias"]) == 1

    # Documento duplicado
    assert client.post(f"{API}/clientes", headers=admin, json=CLIENTE).status_code == 409

    # Búsqueda por nombre y por documento
    r = client.get(f"{API}/clientes", headers=admin, params={"q": "quispe"})
    assert r.json()["total"] == 1
    r = client.get(f"{API}/clientes/documento/DNI/45678912", headers=admin)
    assert r.status_code == 200

    # Edición registra solo los cambios en la bitácora
    editado = {**CLIENTE, "telefono": "999888777", "referencias": []}
    r = client.put(f"{API}/clientes/{c['id']}", headers=admin, json=editado)
    assert r.status_code == 200
    assert r.json()["referencias"] == []
    bit = client.get(f"{API}/auditoria", headers=login_dev(client), params={"entidad": "clientes", "accion": "EDITAR"}).json()
    assert bit["items"][0]["datos_despues"]["telefono"] == "999888777"
    assert "nombres" not in bit["items"][0]["datos_despues"]

    # Baja lógica
    assert client.delete(f"{API}/clientes/{c['id']}", headers=admin).status_code == 200
    assert client.get(f"{API}/clientes", headers=admin).json()["total"] == 0
    assert client.get(f"{API}/clientes", headers=admin, params={"activo": "false"}).json()["total"] == 1


def test_validaciones_documento(client, admin):
    malos = [
        {**CLIENTE, "numero_documento": "1234"},
        {**CLIENTE, "tipo_documento": "RUC", "numero_documento": "30123456789"},
        {**CLIENTE, "tipo_documento": "RUC", "numero_documento": "20123456789", "razon_social": None},
        {**CLIENTE, "nombres": "  "},
    ]
    for datos in malos:
        assert client.post(f"{API}/clientes", headers=admin, json=datos).status_code == 422, datos

    empresa = {"tipo_documento": "RUC", "numero_documento": "20123456789", "razon_social": "Comercial SAC"}
    r = client.post(f"{API}/clientes", headers=admin, json=empresa)
    assert r.status_code == 201
    assert r.json()["nombre_completo"] == "Comercial SAC"


def test_menor_de_edad(client, admin):
    r = client.post(f"{API}/clientes", headers=admin, json={**CLIENTE, "fecha_nacimiento": "2015-01-01"})
    assert r.status_code == 400


def test_lista_negra(client, admin):
    c = client.post(f"{API}/clientes", headers=admin, json=CLIENTE).json()
    r = client.post(f"{API}/clientes/{c['id']}/lista-negra", headers=admin, json={"en_lista_negra": True})
    assert r.status_code == 422  # falta motivo
    r = client.post(f"{API}/clientes/{c['id']}/lista-negra", headers=admin,
                    json={"en_lista_negra": True, "motivo": "Prenda con denuncia policial"})
    assert r.json()["en_lista_negra"] is True
    assert client.get(f"{API}/clientes", headers=admin, params={"lista_negra": True}).json()["total"] == 1
    assert client.get(f"{API}/dashboard/resumen", headers=admin).json()["clientes_lista_negra"] == 1


def test_subir_y_ver_foto(client, admin):
    c = client.post(f"{API}/clientes", headers=admin, json=CLIENTE).json()
    r = client.post(f"{API}/clientes/{c['id']}/archivos/foto", headers=admin,
                    files={"archivo": ("foto.png", PNG, "image/png")})
    assert r.status_code == 200, r.text
    nombre = r.json()["foto"]
    assert client.get(f"{API}/clientes/archivos/{nombre}", headers=admin).status_code == 200
    assert client.get(f"{API}/clientes/archivos/{nombre}").status_code == 401
    assert client.get(f"{API}/clientes/archivos/..%2F..%2Fsecreto.png", headers=admin).status_code == 404

    # Contenido que no es imagen
    r = client.post(f"{API}/clientes/{c['id']}/archivos/firma", headers=admin,
                    files={"archivo": ("x.png", b"no soy imagen", "image/png")})
    assert r.status_code == 400


def test_configuracion(client, admin):
    r = client.put(f"{API}/configuracion/parametros", headers=admin, json={"igv_porcentaje": "abc"})
    assert r.status_code == 400
    r = client.put(f"{API}/configuracion/parametros", headers=admin,
                   json={"igv_porcentaje": "18.00", "whatsapp_activo": True})
    assert r.status_code == 200
    params = {p["clave"]: p["valor"] for p in r.json()}
    assert params["whatsapp_activo"] == "true"

    r = client.put(f"{API}/configuracion/empresa", headers=admin,
                   json={"ruc": "20601234567", "razon_social": "G&V SAC", "nombre_comercial": "G&V", "email": ""})
    assert r.status_code == 200, r.text


def test_sucursales(client, admin):
    # No se puede desactivar la única sucursal
    assert client.delete(f"{API}/sucursales/1", headers=admin).status_code == 400
    r = client.post(f"{API}/sucursales", headers=admin, json={"codigo": "suc2", "nombre": "Sucursal Norte"})
    assert r.status_code == 201
    assert r.json()["codigo"] == "SUC2"
    assert client.delete(f"{API}/sucursales/1", headers=admin).status_code == 200
