import pytest

from app.schemas.identificador import normalizar, texto
from tests.conftest import API


def test_imei():
    assert normalizar("IMEI", "49015420 3237518") == ("IMEI", "490154203237518")
    with pytest.raises(ValueError, match="15 dígitos"):
        normalizar("IMEI", "12345")
    with pytest.raises(ValueError, match="no es válido"):
        normalizar("IMEI", "490154203237519")  # dígito verificador incorrecto


def test_placa():
    assert normalizar("PLACA", "abc123") == ("PLACA", "ABC-123")
    assert normalizar("PLACA", "a1b-234") == ("PLACA", "A1B-234")
    assert normalizar("PLACA", "1234ab") == ("PLACA", "1234-AB")
    assert normalizar("PLACA", "AB1234") == ("PLACA", "AB-1234")
    with pytest.raises(ValueError, match="Placa"):
        normalizar("PLACA", "XYZ")


def test_serie_y_vacio():
    assert normalizar(None, " 5CD123 ") == ("SERIE", "5CD123")
    assert normalizar("IMEI", "  ") == (None, None)
    assert texto("PLACA", "ABC-123") == "Placa ABC-123"
    assert texto(None, None) == ""


def test_empeno_con_imei_y_placa(client, admin):
    cliente = client.post(f"{API}/clientes", headers=admin, json={
        "tipo_documento": "DNI", "numero_documento": "44556677", "nombres": "Luis", "apellido_paterno": "Vega"}).json()
    client.post(f"{API}/caja/abrir", headers=admin, json={"monto_apertura": "3000"})
    base = {"cliente_id": cliente["id"], "monto_prestamo": "300"}
    art = {"categoria_id": 1, "descripcion": "Celular Samsung", "estado_conservacion": "BUENO", "valor_tasacion": "800"}
    r = client.post(f"{API}/empenos", headers=admin, json={**base, "articulos": [{**art, "tipo_identificador": "IMEI", "serie": "123"}]})
    assert r.status_code == 422 and "IMEI" in r.text
    r = client.post(f"{API}/empenos", headers=admin, json={**base, "articulos": [
        {**art, "tipo_identificador": "IMEI", "serie": "490154203237518"},
        {**art, "categoria_id": 8, "descripcion": "Moto Honda", "tipo_identificador": "PLACA", "serie": "1234ab"}]})
    assert r.status_code == 201, r.text
    a = r.json()["articulos"]
    assert (a[0]["tipo_identificador"], a[0]["serie"]) == ("IMEI", "490154203237518")
    assert (a[1]["tipo_identificador"], a[1]["serie"]) == ("PLACA", "1234-AB")
    # Búsqueda y verificación por placa escrita de otra forma
    assert client.get(f"{API}/empenos", headers=admin, params={"q": "1234-AB"}).json()["total"] == 1
    assert client.get(f"{API}/compras/verificar-serie/1234-ab", headers=admin).json()[0]["tipo"] == "EMPENO"
    pdf = client.get(f"{API}/empenos/{r.json()['id']}/contrato.pdf", headers=admin)
    assert pdf.status_code == 200
