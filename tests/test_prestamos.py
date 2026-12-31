from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.core.tiempo import ahora
from app.models import Prestamo
from app.services.amortizacion import cronograma, sumar_meses
from tests.conftest import ADMIN, API, PIN_PRUEBA, dni_de, login

CLIENTE = {"tipo_documento": "DNI", "numero_documento": "45612378", "nombres": "Carla", "apellido_paterno": "Soto"}


# ---------------------------------------------------------------- amortización
def test_frances():
    filas = cronograma(Decimal("1000"), Decimal("5"), 12, "MENSUAL", "FRANCES", date(2026, 1, 31))
    assert filas[0].monto == Decimal("112.83")
    assert filas[0].interes == Decimal("50.00")
    assert sum(f.capital for f in filas) == Decimal("1000")
    assert filas[-1].saldo_despues == 0
    assert filas[1].fecha_vencimiento == date(2026, 2, 28)  # fin de mes
    assert filas[2].fecha_vencimiento == date(2026, 3, 31)


def test_flat_semanal():
    filas = cronograma(Decimal("1000"), Decimal("8"), 4, "SEMANAL", "FLAT", date(2026, 1, 8))
    assert filas[0].capital == Decimal("250.00")
    assert filas[0].interes == Decimal("18.67")
    assert sum(f.interes for f in filas) == Decimal("74.67")
    assert filas[3].fecha_vencimiento == date(2026, 1, 29)


def test_sumar_meses():
    assert sumar_meses(date(2026, 12, 15), 1) == date(2027, 1, 15)


# ---------------------------------------------------------------- flujo
@pytest.fixture()
def base(client, admin):
    cliente = client.post(f"{API}/clientes", headers=admin, json=CLIENTE).json()
    prod = client.post(f"{API}/productos-prestamo", headers=admin, json={
        "nombre": "Test", "tasa_interes_mensual": "5", "metodo_calculo": "FRANCES", "tasa_mora_diaria": "0.3",
        "dias_gracia_mora": 3, "monto_minimo": "100", "monto_maximo": "5000", "cuotas_maximas": 12,
        "frecuencias": ["MENSUAL", "SEMANAL"]}).json()
    client.post(f"{API}/caja/abrir", headers=admin, json={"monto_apertura": "5000"})
    return {"cliente": cliente, "prod": prod}


def solicitar(client, headers, base, **kw):
    datos = {"cliente_id": base["cliente"]["id"], "producto_id": base["prod"]["id"], "monto": "1000",
             "numero_cuotas": 12, "frecuencia": "MENSUAL", **kw}
    return client.post(f"{API}/prestamos", headers=headers, json=datos)


def desembolsado(client, admin, base, **kw):
    p = solicitar(client, admin, base, **kw).json()
    client.post(f"{API}/prestamos/{p['id']}/aprobar", headers=admin, json={})
    r = client.post(f"{API}/prestamos/{p['id']}/desembolsar", headers=admin, json={})
    assert r.status_code == 200, r.text
    return r.json()


def retroceder(db_session, prestamo_id, dias):
    with db_session() as s:
        p = s.get(Prestamo, prestamo_id)
        p.fecha_desembolso -= timedelta(days=dias)
        for c in p.cuotas:
            c.fecha_vencimiento -= timedelta(days=dias)
        s.commit()


def test_flujo_solicitud(client, admin, base):
    r = solicitar(client, admin, base)
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["estado"] == "SOLICITADO"
    assert p["codigo"] == "PRINCIPAL-PR000001"
    assert Decimal(p["cuota_referencial"]) == Decimal("112.83")
    assert len(p["cronograma_propuesto"]) == 12

    # No se desembolsa sin aprobación
    assert client.post(f"{API}/prestamos/{p['id']}/desembolsar", headers=admin, json={}).status_code == 409
    assert client.post(f"{API}/prestamos/{p['id']}/aprobar", headers=admin, json={}).json()["estado"] == "APROBADO"
    r = client.post(f"{API}/prestamos/{p['id']}/desembolsar", headers=admin, json={})
    p = r.json()
    assert p["estado"] == "VIGENTE"
    assert len(p["cronograma"]) == 12
    assert p["deuda"]["cuotas_vencidas"] == 0
    caja = client.get(f"{API}/caja/actual", headers=admin).json()
    assert Decimal(caja["resumen"]["efectivo_esperado"]) == Decimal("4000.00")


def test_validaciones_producto(client, admin, base):
    assert solicitar(client, admin, base, monto="50").status_code == 400
    assert solicitar(client, admin, base, numero_cuotas=24).status_code == 400
    assert solicitar(client, admin, base, frecuencia="QUINCENAL").status_code == 400
    assert solicitar(client, admin, base, tipo_garantia="AVAL").status_code == 422  # sin avales
    r = solicitar(client, admin, base, tipo_garantia="AVAL", avales=[
        {"numero_documento": "12345678", "nombre": "Pedro Aval", "relacion": "Hermano"}])
    assert r.status_code == 201
    assert r.json()["avales"][0]["nombre"] == "Pedro Aval"


def test_pagos_parciales_mora_y_cancelacion(client, admin, base, db_session):
    p = desembolsado(client, admin, base)
    # Pago adelantado parcial: primero interés de la cuota 1
    r = client.post(f"{API}/prestamos/{p['id']}/pagos", headers=admin, json={"monto": "60"})
    assert r.status_code == 201, r.text
    pago = r.json()
    assert Decimal(pago["aplicado_interes"]) == Decimal("50.00")
    assert Decimal(pago["aplicado_capital"]) == Decimal("10.00")
    det = client.get(f"{API}/prestamos/{p['id']}", headers=admin).json()
    assert det["cronograma"][0]["estado"] == "PARCIAL"

    # 40 días después: cuota 1 vencida hace ~10 días (más de 3 de tolerancia) -> mora
    retroceder(db_session, p["id"], 40)
    det = client.get(f"{API}/prestamos/{p['id']}", headers=admin).json()
    d = det["deuda"]
    assert d["cuotas_vencidas"] == 1
    assert d["dias_atraso"] >= 9
    assert Decimal(d["mora"]) > 0
    listado = client.get(f"{API}/prestamos", headers=admin, params={"atrasados": True}).json()
    assert listado["total"] == 1 and listado["items"][0]["dias_atraso"] == d["dias_atraso"]

    # Condonar toda la mora y pagar lo vencido
    mora = d["mora"]
    r = client.post(f"{API}/prestamos/{p['id']}/pagos", headers=admin, json={
        "monto": str(Decimal(d["total_vencido"]) - Decimal(mora)), "descuento_mora": mora,
        "motivo_descuento": "Primera vez"})
    assert r.status_code == 201, r.text
    assert Decimal(r.json()["descuento_mora"]) == Decimal(mora)
    det = client.get(f"{API}/prestamos/{p['id']}", headers=admin).json()
    assert det["cronograma"][0]["estado"] == "PAGADA"
    assert det["deuda"]["cuotas_vencidas"] == 0

    # Cancelación anticipada: no se cobra el interés futuro
    total = Decimal(det["deuda"]["total_cancelacion"])
    assert total < Decimal(det["deuda"]["total_pendiente"])
    r = client.post(f"{API}/prestamos/{p['id']}/pagos", headers=admin, json={"tipo": "CANCELACION"})
    assert r.status_code == 201, r.text
    assert Decimal(r.json()["total"]) == total
    assert Decimal(r.json()["interes_no_devengado"]) > 0
    det = client.get(f"{API}/prestamos/{p['id']}", headers=admin).json()
    assert det["estado"] == "CANCELADO"
    assert Decimal(det["saldo_capital"]) == 0
    assert client.post(f"{API}/prestamos/{p['id']}/pagos", headers=admin, json={"monto": "1"}).status_code == 409

    # Evaluación: pagó con atraso -> calificación C (más de 8 días)
    ev = client.get(f"{API}/prestamos/evaluacion/{base['cliente']['id']}", headers=admin).json()
    assert ev["prestamos_cancelados"] == 1
    assert ev["calificacion"] == "C"


def test_pago_excesivo(client, admin, base):
    p = desembolsado(client, admin, base, monto="500", numero_cuotas=2)
    r = client.post(f"{API}/prestamos/{p['id']}/pagos", headers=admin, json={"monto": "5000"})
    assert r.status_code == 400


def test_descuento_requiere_supervisor(client, admin, base, db_session):
    catalogo = client.get(f"{API}/permisos/catalogo", headers=admin).json()
    codigos = {"prestamos.ver", "prestamos.pagar", "prestamos.crear", "caja.operar"}
    ids = [a["id"] for m in catalogo for a in m["acciones"] if a["codigo"] in codigos]
    rol = client.post(f"{API}/roles", headers=admin, json={"nombre": "Cobrador", "permiso_ids": ids}).json()
    client.post(f"{API}/usuarios", headers=admin, json={"username": "cobra1", "dni": dni_de("cobra1"), "nombre_completo": "Cobrador Uno",
                "pin": PIN_PRUEBA, "rol_id": rol["id"], "sucursal_id": 1})
    cobrador = login(client, "cobra1")
    client.post(f"{API}/caja/abrir", headers=cobrador, json={"monto_apertura": "0"})

    # El cobrador no puede cambiar la tasa ni aprobar
    assert solicitar(client, cobrador, base, tasa_interes_mensual="3").status_code == 403
    p = desembolsado(client, admin, base)
    retroceder(db_session, p["id"], 40)
    mora = client.get(f"{API}/prestamos/{p['id']}", headers=admin).json()["deuda"]["mora"]
    cuerpo = {"monto": "10", "descuento_mora": mora, "motivo_descuento": "Acuerdo"}
    assert client.post(f"{API}/prestamos/{p['id']}/pagos", headers=cobrador, json=cuerpo).status_code == 403
    cuerpo["autorizacion"] = ADMIN
    r = client.post(f"{API}/prestamos/{p['id']}/pagos", headers=cobrador, json=cuerpo)
    assert r.status_code == 201, r.text
    assert r.json()["autorizado_por"]["username"] == "admin"


def test_limite_credito_y_lista_negra(client, admin, base):
    c = base["cliente"]
    client.put(f"{API}/clientes/{c['id']}", headers=admin, json={**CLIENTE, "limite_credito": "1500"})
    desembolsado(client, admin, base, monto="1000")
    r = solicitar(client, admin, base, monto="600")
    assert r.status_code == 400 and "límite" in r.json()["detail"]
    assert solicitar(client, admin, base, monto="500").status_code == 201

    client.post(f"{API}/clientes/{c['id']}/lista-negra", headers=admin, json={"en_lista_negra": True, "motivo": "Fraude"})
    assert solicitar(client, admin, base, monto="100").status_code == 409


def test_rechazo_y_anulacion(client, admin, base):
    p = solicitar(client, admin, base).json()
    r = client.post(f"{API}/prestamos/{p['id']}/rechazar", headers=admin, json={"motivo": "Sin capacidad de pago"})
    assert r.json()["estado"] == "RECHAZADO"

    p = desembolsado(client, admin, base)
    r = client.post(f"{API}/prestamos/{p['id']}/anular", headers=admin, json={"motivo": "Error de monto"})
    assert r.json()["estado"] == "ANULADO"
    caja = client.get(f"{API}/caja/actual", headers=admin).json()
    assert Decimal(caja["resumen"]["efectivo_esperado"]) == Decimal("5000.00")


def test_pdfs_y_dashboard(client, admin, base):
    p = desembolsado(client, admin, base, tipo_garantia="AVAL", avales=[
        {"numero_documento": "12345678", "nombre": "Pedro Aval"}])
    pago = client.post(f"{API}/prestamos/{p['id']}/pagos", headers=admin, json={"monto": "112.83"}).json()
    for url in (f"/prestamos/{p['id']}/contrato.pdf", f"/prestamos/{p['id']}/declaracion-jurada.pdf", f"/prestamos/{p['id']}/cronograma.pdf",
                f"/prestamos/pagos/{pago['id']}/ticket.pdf"):
        r = client.get(f"{API}{url}", headers=admin)
        assert r.status_code == 200, url
        assert r.content.startswith(b"%PDF")
    res = client.get(f"{API}/dashboard/resumen", headers=admin).json()
    assert res["prestamos_vigentes"] == 1
    assert Decimal(res["cobrado_prestamos_hoy"]) == Decimal("112.83")


def test_simulador(client, admin):
    r = client.post(f"{API}/prestamos/simular", headers=admin, json={
        "monto": "1000", "tasa_interes_mensual": "5", "numero_cuotas": 12, "frecuencia": "MENSUAL"})
    assert Decimal(r.json()["cuota"]) == Decimal("112.83")
    assert r.json()["cronograma"][0]["fecha_vencimiento"] > str(ahora().date())


def test_declaracion_jurada_con_garantia(client, admin, base):
    p = desembolsado(client, admin, base, tipo_garantia="GARANTIA", descripcion_garantia="Moto Honda 2020 placa AB-123",
                     valor_garantia="3500", proposito="Capital de trabajo", ingreso_mensual="2500")
    r = client.get(f"{API}/prestamos/{p['id']}/declaracion-jurada.pdf", headers=admin)
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
