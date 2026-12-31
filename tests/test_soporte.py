import io

from tests.conftest import API, PIN_PRUEBA, dni_de, login

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def _usuario(client, admin, username):
    rol = client.post(f"{API}/roles", headers=admin, json={"nombre": f"Rol {username}", "permiso_ids": []}).json()
    r = client.post(f"{API}/usuarios", headers=admin, json={
        "username": username, "dni": dni_de(username), "nombre_completo": username.title(), "pin": PIN_PRUEBA,
        "rol_id": rol["id"], "sucursal_id": 1})
    assert r.status_code == 201, r.text
    return login(client, username)


def test_flujo_de_un_ticket(client, admin, dev):
    ana = _usuario(client, admin, "ana")
    beto = _usuario(client, admin, "beto")

    r = client.post(f"{API}/soporte/tickets", headers=ana, data={
        "titulo": "No imprime el ticket", "descripcion": "Al cobrar un empeño no sale el ticket.",
        "categoria": "ERROR", "prioridad": "ALTA", "pagina": "/caja"},
        files=[("imagenes", ("captura.png", io.BytesIO(PNG), "image/png"))])
    assert r.status_code == 201, r.text
    t = r.json()
    assert t["estado"] == "ABIERTO" and len(t["adjuntos"]) == 1 and t["pagina"] == "/caja"
    archivo = t["adjuntos"][0]["archivo"]

    # Otro usuario no lo ve ni su imagen; el autor y soporte sí
    assert client.get(f"{API}/soporte/tickets/{t['id']}", headers=beto).status_code == 404
    assert client.get(f"{API}/soporte/archivos/{archivo}", headers=beto).status_code == 404
    assert client.get(f"{API}/soporte/archivos/{archivo}", headers=ana).status_code == 200
    assert client.get(f"{API}/soporte/tickets", headers=beto).json()["total"] == 0
    assert client.get(f"{API}/soporte/tickets", headers=dev).json()["total"] == 1
    assert client.get(f"{API}/soporte/tickets", headers=admin).json()["total"] == 0  # el administrador no es soporte

    # El autor no cambia la prioridad; soporte responde y el ticket pasa a «En progreso»
    assert client.patch(f"{API}/soporte/tickets/{t['id']}", headers=ana, json={"prioridad": "URGENTE"}).status_code == 403
    r = client.post(f"{API}/soporte/tickets/{t['id']}/respuestas", headers=dev, data={"mensaje": "Revisando la ticketera."})
    assert r.status_code == 201, r.text
    t = r.json()
    assert t["estado"] == "EN_PROGRESO" and t["respuestas"][0]["de_soporte"] is True

    t = client.patch(f"{API}/soporte/tickets/{t['id']}", headers=dev, json={"estado": "RESUELTO"}).json()
    assert t["estado"] == "RESUELTO" and t["cerrado_en"]
    # El autor responde que sigue fallando: se reabre
    t = client.post(f"{API}/soporte/tickets/{t['id']}/respuestas", headers=ana, data={"mensaje": "Sigue igual"}).json()
    assert t["estado"] == "ABIERTO" and t["respuestas"][1]["de_soporte"] is False and t["respuestas_total"] == 2

    # El autor lo cierra; cerrado ya no admite respuestas
    t = client.patch(f"{API}/soporte/tickets/{t['id']}", headers=ana, json={"estado": "CERRADO"}).json()
    assert t["estado"] == "CERRADO"
    assert client.post(f"{API}/soporte/tickets/{t['id']}/respuestas", headers=ana, data={"mensaje": "hola"}).status_code == 400

    assert client.get(f"{API}/soporte/resumen", headers=dev).json()["CERRADO"] == 1
    lista = client.get(f"{API}/soporte/tickets", headers=dev, params={"q": f"#{t['id']}"}).json()
    assert lista["total"] == 1 and lista["items"][0]["respuestas_total"] == 2


def test_validaciones(client, admin):
    base = {"titulo": "Título válido", "descripcion": "Una descripción suficiente"}
    assert client.post(f"{API}/soporte/tickets", headers=admin, data={**base, "titulo": "abc"}).status_code == 422
    assert client.post(f"{API}/soporte/tickets", headers=admin, data={**base, "prioridad": "MAXIMA"}).status_code == 422
    falsa = [("imagenes", ("x.png", io.BytesIO(b"no es imagen"), "image/png"))]
    assert client.post(f"{API}/soporte/tickets", headers=admin, data=base, files=falsa).status_code == 400
    muchas = [("imagenes", (f"{i}.png", io.BytesIO(PNG), "image/png")) for i in range(4)]
    assert client.post(f"{API}/soporte/tickets", headers=admin, data=base, files=muchas).status_code == 400
    grande = [("imagenes", ("g.png", io.BytesIO(PNG + b"\x00" * (2 * 1024 * 1024)), "image/png"))]
    assert client.post(f"{API}/soporte/tickets", headers=admin, data=base, files=grande).status_code == 400
    # Ninguno de los intentos fallidos dejó tickets a medias
    assert client.get(f"{API}/soporte/tickets", headers=admin).json()["total"] == 0
