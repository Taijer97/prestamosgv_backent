import json
from datetime import timedelta
from decimal import Decimal

import httpx
import pytest

from app.api import comprobantes as api_comprobantes
from app.core.config import settings
from app.core.tiempo import ahora
from app.main import app
from app.models import Empeno, Notificacion
from app.services import notificaciones as svc
from tests.conftest import API

CLIENTE = {"tipo_documento": "DNI", "numero_documento": "40112233", "nombres": "ANA LUCIA", "apellido_paterno": "Ríos",
           "telefono": "987 654 321"}


@pytest.fixture()
def base(client, admin):
    cliente = client.post(f"{API}/clientes", headers=admin, json=CLIENTE).json()
    client.post(f"{API}/caja/abrir", headers=admin, json={"monto_apertura": "5000"})
    client.put(f"{API}/configuracion/parametros", headers=admin, json={"whatsapp_activo": "true"})
    return {"cliente": cliente}


def empeno(client, admin, cliente_id):
    return client.post(f"{API}/empenos", headers=admin, json={
        "cliente_id": cliente_id, "monto_prestamo": "300",
        "articulos": [{"categoria_id": 1, "descripcion": "Celular", "estado_conservacion": "BUENO", "valor_tasacion": "800"}],
    }).json()


def mover(db_session, empeno_id, dias):
    with db_session() as s:
        e = s.get(Empeno, empeno_id)
        e.fecha_inicio -= timedelta(days=dias)
        e.fecha_vencimiento -= timedelta(days=dias)
        s.commit()


# ---------------------------------------------------------------- WhatsApp
def test_telefono_internacional():
    assert svc.telefono_internacional("987 654 321") == "51987654321"
    assert svc.telefono_internacional("+51 987654321") == "51987654321"
    assert svc.telefono_internacional("014567890") is None
    assert svc.telefono_internacional(None) is None


def test_generar_recordatorios(client, admin, base, db_session):
    e = empeno(client, admin, base["cliente"]["id"])
    mover(db_session, e["id"], 28)  # vence en 2 días
    sin_tel = client.post(f"{API}/clientes", headers=admin, json={**CLIENTE, "numero_documento": "40112234", "telefono": ""}).json()
    e2 = empeno(client, admin, sin_tel["id"])
    mover(db_session, e2["id"], 29)

    r = client.post(f"{API}/notificaciones/generar", headers=admin).json()
    assert r["creadas"] == 2
    # Idempotente
    assert client.post(f"{API}/notificaciones/generar", headers=admin).json()["creadas"] == 0

    lista = client.get(f"{API}/notificaciones", headers=admin).json()["items"]
    por_cliente = {n["cliente"]["id"]: n for n in lista}
    n = por_cliente[base["cliente"]["id"]]
    assert n["tipo"] == "EMPENO_POR_VENCER" and n["estado"] == "PENDIENTE"
    assert "Ana," in n["mensaje"] and e["codigo"] in n["mensaje"]
    assert n["enlace"].startswith("https://wa.me/51987654321?text=")
    assert por_cliente[sin_tel["id"]]["estado"] == "OMITIDO"

    r = client.post(f"{API}/notificaciones/{n['id']}/marcar-enviado", headers=admin).json()
    assert r["estado"] == "ENVIADO" and r["canal"] == "ENLACE"

    # Pasa a gracia: nuevo recordatorio de tipo distinto
    mover(db_session, e["id"], 5)
    assert client.post(f"{API}/notificaciones/generar", headers=admin).json()["creadas"] >= 1
    tipos = {x["tipo"] for x in client.get(f"{API}/notificaciones", headers=admin).json()["items"]}
    assert "EMPENO_VENCIDO" in tipos


def test_desactivado_no_genera(client, admin, base, db_session):
    client.put(f"{API}/configuracion/parametros", headers=admin, json={"whatsapp_activo": "false"})
    e = empeno(client, admin, base["cliente"]["id"])
    mover(db_session, e["id"], 29)
    assert client.post(f"{API}/notificaciones/generar", headers=admin).json()["creadas"] == 0


def test_plantillas(client, admin):
    r = client.put(f"{API}/notificaciones/plantillas/EMPENO_POR_VENCER", headers=admin,
                   json={"texto": "Hola {nombre_inexistente}, vence pronto"})
    assert r.status_code == 400
    r = client.put(f"{API}/notificaciones/plantillas/EMPENO_POR_VENCER", headers=admin,
                   json={"texto": "Hola {cliente}, su empeño {codigo} vence el {fecha}.", "plantilla_meta": "recordatorio"})
    assert r.status_code == 200


def test_envio_por_api(client, admin, base, db_session, monkeypatch):
    monkeypatch.setattr(settings, "WHATSAPP_TOKEN", "token-prueba")
    monkeypatch.setattr(settings, "WHATSAPP_PHONE_NUMBER_ID", "123")
    client.put(f"{API}/configuracion/parametros", headers=admin, json={"whatsapp_modo": "API"})
    client.put(f"{API}/notificaciones/plantillas/EMPENO_POR_VENCER", headers=admin,
               json={"texto": "Hola {cliente} {codigo} {fecha} {monto}", "plantilla_meta": "recordatorio_empeno"})
    e = empeno(client, admin, base["cliente"]["id"])
    mover(db_session, e["id"], 28)

    enviados = []

    def manejador(req: httpx.Request):
        enviados.append(json.loads(req.content))
        assert req.headers["Authorization"] == "Bearer token-prueba"
        return httpx.Response(200, json={"messages": [{"id": "wamid.X"}]})

    with db_session() as s:
        assert svc.generar(s) == 1
        r = svc.enviar_pendientes(s, httpx.Client(transport=httpx.MockTransport(manejador)))
        assert r == {"enviados": 1, "errores": 0}
        n = s.query(Notificacion).one()
        assert n.estado == "ENVIADO" and n.id_externo == "wamid.X"
    plantilla = enviados[0]["template"]
    assert plantilla["name"] == "recordatorio_empeno"
    assert [p["text"] for p in plantilla["components"][0]["parameters"]][1] == e["codigo"]


# ---------------------------------------------------------------- facturación
class NubefactFalso:
    def __init__(self):
        self.enviados = []

    def emitir(self, cuerpo):
        self.enviados.append(cuerpo)
        return {"aceptada_por_sunat": cuerpo["tipo_de_comprobante"] == 1, "enlace_del_pdf": "https://pdf",
                "sunat_description": "La Factura ha sido aceptada", "codigo_hash": "abc"}

    def consultar(self, c):
        return {"aceptada_por_sunat": True, "sunat_description": "Aceptada"}

    def anular(self, c, motivo):
        return {"numero": 1}


@pytest.fixture()
def nube(monkeypatch):
    falso = NubefactFalso()
    monkeypatch.setattr(settings, "NUBEFACT_RUTA", "https://demo")
    monkeypatch.setattr(settings, "NUBEFACT_TOKEN", "t")
    app.dependency_overrides[api_comprobantes.proveedor] = lambda: falso
    yield falso
    app.dependency_overrides.pop(api_comprobantes.proveedor, None)


def vender(client, admin, cliente_id=None, precio="236"):
    c = client.post(f"{API}/clientes", headers=admin, json={**CLIENTE, "numero_documento": "40999888"}).json() \
        if cliente_id == "nuevo" else None
    compra = client.post(f"{API}/compras", headers=admin, json={"cliente_id": 1, "articulos": [
        {"categoria_id": 1, "descripcion": "Parlante JBL", "estado_conservacion": "BUENO", "precio_compra": "100",
         "precio_venta": precio}]}).json()
    pid = compra["productos"][0]["id"]
    return client.post(f"{API}/ventas", headers=admin, json={
        "cliente_id": (c["id"] if c else cliente_id), "lineas": [{"producto_id": pid, "precio": precio}]}).json()


def test_facturacion(client, admin, base, nube):
    v = vender(client, admin)
    assert client.post(f"{API}/ventas/{v['id']}/comprobante", headers=admin, json={"tipo": "BOLETA"}).status_code == 409  # desactivada
    client.put(f"{API}/configuracion/parametros", headers=admin, json={"facturacion_electronica_activa": "true"})

    assert client.post(f"{API}/ventas/{v['id']}/comprobante", headers=admin, json={"tipo": "FACTURA"}).status_code == 400  # sin RUC
    r = client.post(f"{API}/ventas/{v['id']}/comprobante", headers=admin, json={"tipo": "BOLETA"})
    assert r.status_code == 201, r.text
    c = r.json()
    assert c["numero_completo"] == "B001-00000001" and c["estado"] == "PENDIENTE"
    assert Decimal(c["gravada"]) == Decimal("200.00") and Decimal(c["igv"]) == Decimal("36.00")
    cuerpo = nube.enviados[0]
    assert cuerpo["cliente_tipo_de_documento"] == "-" and cuerpo["items"][0]["valor_unitario"] == "200.00"
    # No se emite dos veces ni se anula la venta con comprobante vigente
    assert client.post(f"{API}/ventas/{v['id']}/comprobante", headers=admin, json={"tipo": "BOLETA"}).status_code == 409
    assert client.post(f"{API}/ventas/{v['id']}/anular", headers=admin, json={"motivo": "Devolución"}).status_code == 409
    assert client.get(f"{API}/ventas/{v['id']}", headers=admin).json()["comprobante"]["numero_completo"] == "B001-00000001"

    assert client.post(f"{API}/comprobantes/{c['id']}/consultar", headers=admin).json()["estado"] == "ACEPTADO"
    r = client.post(f"{API}/comprobantes/{c['id']}/anular", headers=admin, json={"motivo": "Devolución del cliente"})
    assert r.json()["estado"] == "ANULADO"
    assert client.post(f"{API}/ventas/{v['id']}/anular", headers=admin, json={"motivo": "Devolución"}).status_code == 200

    # Boleta sin DNI por encima del tope
    v2 = vender(client, admin, precio="800")
    assert client.post(f"{API}/ventas/{v2['id']}/comprobante", headers=admin, json={"tipo": "BOLETA"}).status_code == 400

    # Factura a cliente con RUC
    ruc = client.post(f"{API}/clientes", headers=admin, json={"tipo_documento": "RUC", "numero_documento": "20601234567",
                                                              "razon_social": "Comercial Lima SAC"}).json()
    v3 = vender(client, admin, cliente_id=ruc["id"])
    r = client.post(f"{API}/ventas/{v3['id']}/comprobante", headers=admin, json={"tipo": "FACTURA"}).json()
    assert r["numero_completo"] == "F001-00000001" and r["estado"] == "ACEPTADO"
    assert nube.enviados[-1]["cliente_tipo_de_documento"] == "6"


def test_error_del_proveedor_se_reintenta(client, admin, base, nube):
    client.put(f"{API}/configuracion/parametros", headers=admin, json={"facturacion_electronica_activa": "true"})
    v = vender(client, admin)
    nube.emitir = lambda cuerpo: {"errors": "Servicio no disponible"}
    c = client.post(f"{API}/ventas/{v['id']}/comprobante", headers=admin, json={"tipo": "BOLETA"}).json()
    assert c["estado"] == "ERROR" and "no disponible" in c["descripcion_sunat"]
    nube.emitir = NubefactFalso().emitir
    c = client.post(f"{API}/comprobantes/{c['id']}/reintentar", headers=admin).json()
    assert c["estado"] == "PENDIENTE" and c["numero_completo"] == "B001-00000001"  # conserva el número


# ---------------------------------------------------------------- reportes
def test_reportes(client, admin, base, db_session):
    e = empeno(client, admin, base["cliente"]["id"])
    mover(db_session, e["id"], 40)  # en gracia, por rematar pronto
    client.post(f"{API}/empenos", headers=admin, json={"cliente_id": base["cliente"]["id"], "monto_prestamo": "200",
                "articulos": [{"categoria_id": 2, "descripcion": "Laptop", "estado_conservacion": "BUENO", "valor_tasacion": "600"}]})
    otro = empeno(client, admin, base["cliente"]["id"])
    client.post(f"{API}/empenos/{otro['id']}/pagos", headers=admin, json={})

    r = client.get(f"{API}/reportes/cartera-empenos", headers=admin).json()
    assert r["totales"]["VENCIDO"]["cantidad"] == 1
    assert r["por_rematar"][0]["codigo"] == e["codigo"]

    hoy = str(ahora().date())
    flujo = client.get(f"{API}/reportes/flujo-caja", headers=admin, params={"desde": hoy, "hasta": hoy}).json()
    assert Decimal(flujo["egresos"]) == Decimal("800.00")
    mensual = client.get(f"{API}/reportes/mensual", headers=admin, params={"anio": ahora().year}).json()
    assert Decimal(mensual["meses"][ahora().month - 1]["empenos"]) > 0
    top = client.get(f"{API}/reportes/clientes", headers=admin, params={"desde": hoy, "hasta": hoy}).json()
    assert top["clientes"][0]["id"] == base["cliente"]["id"]
    assert client.get(f"{API}/reportes/cartera-prestamos", headers=admin).json()["morosidad"] == "0"

    for ruta, params in (("cartera-empenos", {}), ("cartera-prestamos", {}), ("flujo-caja", {"desde": hoy, "hasta": hoy}),
                         ("mensual", {"anio": ahora().year}), ("clientes", {"desde": hoy, "hasta": hoy})):
        x = client.get(f"{API}/reportes/{ruta}", headers=admin, params={**params, "formato": "xlsx"})
        assert x.status_code == 200 and x.content[:2] == b"PK", ruta


def test_dashboard_movimiento(client, admin, base):
    empeno(client, admin, base["cliente"]["id"])
    r = client.get(f"{API}/dashboard/movimiento", headers=admin, params={"meses": 7}).json()
    assert len(r) == 7
    assert r[-1]["mes"] == ahora().month and r[-1]["empenos"] == 300
    assert r[-1]["prestamos"] == 0
    res = client.get(f"{API}/dashboard/resumen", headers=admin).json()
    assert res["pagos_empenos_hoy"] == 0 and "pagos_prestamos_hoy" in res


def test_sucursal_exonerada_de_igv(client, admin, base, nube):
    """Ley de la Amazonía: la sucursal exonerada vende sin IGV; las ventas anteriores no cambian."""
    gravada = vender(client, admin)
    assert gravada["afectacion_igv"] == "GRAVADO" and Decimal(gravada["igv"]) == Decimal("36.00")

    s = client.get(f"{API}/sucursales/1", headers=admin).json()
    r = client.put(f"{API}/sucursales/1", headers=admin, json={
        **{k: v for k, v in s.items() if k != "id"}, "exonerada_igv": True})
    assert r.status_code == 200, r.text
    assert r.json()["exonerada_igv"] is True

    v = vender(client, admin)
    assert v["afectacion_igv"] == "EXONERADO" and Decimal(v["igv"]) == 0 and Decimal(v["total"]) == 236
    assert client.get(f"{API}/ventas/{gravada['id']}", headers=admin).json()["afectacion_igv"] == "GRAVADO"
    assert client.get(f"{API}/ventas/{v['id']}/ticket.pdf", headers=admin).status_code == 200

    client.put(f"{API}/configuracion/parametros", headers=admin, json={"facturacion_electronica_activa": "true"})
    c = client.post(f"{API}/ventas/{v['id']}/comprobante", headers=admin, json={"tipo": "BOLETA"}).json()
    assert Decimal(c["gravada"]) == 0 and Decimal(c["exonerada"]) == 236 and Decimal(c["igv"]) == 0
    cuerpo = nube.enviados[-1]
    assert cuerpo["items"][0]["tipo_de_igv"] == 8 and cuerpo["items"][0]["valor_unitario"] == "236.00"
    assert cuerpo["total_exonerada"] == "236.00" and cuerpo["total_gravada"] == ""
    assert "AMAZONÍA" in cuerpo["observaciones"]
