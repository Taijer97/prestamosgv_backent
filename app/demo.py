"""Datos de demostración: simula ~5 meses de operación del negocio con la lógica real del sistema.

Uso (con la base configurada en DATABASE_URL, ya migrada):
    python -m app.demo                 # solo si la base no tiene clientes
    python -m app.demo --forzar        # agrega datos aunque ya haya información (no borra nada)
    python -m app.demo --dias 90       # simula otro periodo

Crea usuarios de demostración (ver USUARIOS_DEMO: DNI; PIN en PIN_DEMO), clientes, empeños (vigentes, en
gracia, refrendados, desempeñados y rematados), préstamos (al día, con atraso y cancelados), inventario, ventas,
compras, apartados, gastos, cajas diarias con cuadre y recordatorios. Cada operación pasa por la API, así que
los intereses, la mora, la caja y la auditoría quedan consistentes. Nunca se ejecuta en producción.
"""

import argparse
import random
import sys
from datetime import date, datetime, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.security import crear_token, hash_password
from app.core.tiempo import _ZONA, fijar_desfase
from app.main import app
from app.models import Cliente, Rol, Sucursal, Usuario
from app.seed import ejecutar as seed_basico

API = "/api/v1"
PIN_DEMO = "246813"  # PIN de 6 dígitos de todos los usuarios de demostración
USUARIOS_DEMO = {  # username: (nombre, rol, DNI para ingresar)
    "gerente1": ("Mariela Gonzales Ríos", "Gerente", "70000001"),
    "cajero1": ("Kevin Vásquez Lozano", "Cajero", "70000002"),
    "valuador1": ("Óscar Medina Paredes", "Valuador", "70000003"),
}
PERMISOS_ROL = {
    "Cajero": {
        "clientes.ver", "clientes.crear", "clientes.editar", "empenos.ver", "empenos.crear", "empenos.pagar",
        "prestamos.ver", "prestamos.crear", "prestamos.pagar", "prestamos.desembolsar", "caja.operar",
        "caja.movimientos", "ventas.ver", "ventas.crear", "apartados.ver", "apartados.crear", "apartados.pagar",
        "compras.ver", "compras.crear", "inventario.ver", "gastos.ver", "gastos.crear", "notificaciones.ver",
        "notificaciones.enviar", "categorias.ver", "productos_prestamo.ver",
    },
    "Valuador": {"clientes.ver", "empenos.ver", "empenos.crear", "inventario.ver", "inventario.editar", "categorias.ver"},
    "Gerente": None,  # todos menos administración de usuarios/roles
}
NO_GERENTE = {"usuarios.crear", "usuarios.editar", "usuarios.eliminar", "roles.crear", "roles.editar", "roles.eliminar"}

NOMBRES = [
    ("Rosa María", "Huamán", "Torres", "F"), ("Carlos Alberto", "Quispe", "Mamani", "M"), ("Lucía", "Flores", "Rojas", "F"),
    ("Jorge Luis", "Paz", "Salinas", "M"), ("Ana Cecilia", "Ríos", "Vargas", "F"), ("Pedro", "Salas", "Chávez", "M"),
    ("Milagros", "Castillo", "Ramos", "F"), ("José Antonio", "Mendoza", "Cruz", "M"), ("Gladys", "Espinoza", "Díaz", "F"),
    ("Luis Fernando", "Vega", "Ortiz", "M"), ("Karina", "Torres", "Gutiérrez", "F"), ("Miguel Ángel", "Ramírez", "Soto", "M"),
    ("Patricia", "Cárdenas", "León", "F"), ("Juan Carlos", "Huanca", "Condori", "M"), ("Elizabeth", "Rojas", "Pérez", "F"),
    ("Raúl", "Zapata", "Medina", "M"), ("Yolanda", "Cáceres", "Silva", "F"), ("Víctor Hugo", "Palomino", "Arias", "M"),
    ("Roxana", "Delgado", "Campos", "F"), ("Wilmer", "Ccahuana", "Huamaní", "M"), ("Sonia", "Navarro", "Reyes", "F"),
    ("Diego Armando", "Aguilar", "Benites", "M"), ("Flor de María", "Lozano", "Tapia", "F"), ("Edwin", "Mamani", "Apaza", "M"),
    ("Jessica", "Paredes", "Villanueva", "F"), ("Héctor", "Chumpitaz", "Bravo", "M"), ("Nancy", "Gamarra", "Luna", "F"),
    ("Iván", "Coronado", "Peña", "M"),
]
DISTRITOS = ["San Juan de Lurigancho", "Comas", "Los Olivos", "Ate", "Villa El Salvador", "San Martín de Porres",
             "Independencia", "Puente Piedra", "Carabayllo", "Villa María del Triunfo", "Santa Anita", "El Agustino"]
OCUPACIONES = ["Comerciante", "Mototaxista", "Costurera", "Albañil", "Bodeguero", "Estudiante", "Chofer", "Cocinera",
               "Vendedor ambulante", "Técnico electricista", "Peluquera", "Mecánico"]

# categoria (por nombre parcial), descripción, marca, modelo, tipo de identificador, tasación mínima-máxima
CATALOGO = [
    ("Celulares", "Celular Samsung Galaxy A54", "Samsung", "A54", "IMEI", 700, 1100),
    ("Celulares", "Celular iPhone 12 128GB", "Apple", "iPhone 12", "IMEI", 1200, 1800),
    ("Celulares", "Celular Xiaomi Redmi Note 12", "Xiaomi", "Note 12", "IMEI", 450, 750),
    ("Celulares", "Tablet Samsung Tab A8", "Samsung", "Tab A8", "IMEI", 400, 650),
    ("Laptops", "Laptop Lenovo IdeaPad 3 Core i5", "Lenovo", "IdeaPad 3", "SERIE", 1100, 1700),
    ("Laptops", "Laptop HP 15 Ryzen 5 8GB", "HP", "15-ef", "SERIE", 1000, 1600),
    ("Laptops", "PC de escritorio Core i3 con monitor", "Genérica", None, "SERIE", 700, 1100),
    ("Televisores", "Televisor LG 50 pulgadas 4K", "LG", "50UQ75", "SERIE", 900, 1500),
    ("Televisores", "Equipo de sonido Sony", "Sony", "MHC-V13", "SERIE", 400, 800),
    ("Electrodomésticos", "Refrigeradora Samsung 300L", "Samsung", "RT29", "SERIE", 800, 1300),
    ("Electrodomésticos", "Lavadora LG 13kg", "LG", "WT13", "SERIE", 700, 1200),
    ("Electrodomésticos", "Horno microondas Panasonic", "Panasonic", "NN-ST34", "SERIE", 150, 300),
    ("Herramientas", "Taladro percutor Bosch", "Bosch", "GSB 13 RE", "SERIE", 180, 350),
    ("Herramientas", "Amoladora DeWalt 4.5\"", "DeWalt", "DWE4010", "SERIE", 150, 300),
    ("Herramientas", "Soldadora inverter Truper", "Truper", "SOT-130", "SERIE", 300, 600),
    ("Consolas", "PlayStation 5 con 2 mandos", "Sony", "PS5", "SERIE", 1400, 2000),
    ("Consolas", "Nintendo Switch OLED", "Nintendo", "OLED", "SERIE", 800, 1200),
    ("Instrumentos", "Guitarra electroacústica Yamaha", "Yamaha", "FX310", "SERIE", 350, 700),
    ("Motos", "Moto Honda CB190R", "Honda", "CB190R", "PLACA", 4500, 7000),
    ("Motos", "Bicicleta montañera Monark aro 29", "Monark", "Aro 29", "SERIE", 500, 900),
]


class Demo:
    def __init__(self, dias: int, semilla: int):
        self.dias = dias
        self.r = random.Random(semilla)
        self.c = TestClient(app)
        self.tokens: dict[str, str] = {}
        self.dni_usados: set[str] = set()
        self.plan_empenos: dict[int, dict] = {}
        self.plan_prestamos: dict[int, dict] = {}
        self.apartados: list[int] = []
        self.contador = {"empeños": 0, "pagos de empeño": 0, "préstamos": 0, "pagos de préstamo": 0, "ventas": 0,
                         "compras": 0, "apartados": 0, "gastos": 0, "cajas cerradas": 0}

    # ------------------------------------------------------------------ utilidades
    def h(self, usuario: str) -> dict:
        return {"Authorization": f"Bearer {self.tokens[usuario]}"}

    def api(self, metodo: str, ruta: str, usuario: str = "admin", ok=(200, 201), **kw):
        r = self.c.request(metodo, API + ruta, headers=self.h(usuario), **kw)
        if r.status_code not in ok:
            raise RuntimeError(f"{metodo} {ruta} -> {r.status_code}: {r.text[:300]}")
        return r.json() if r.content else None

    def intentar(self, metodo: str, ruta: str, usuario: str = "admin", **kw):
        r = self.c.request(metodo, API + ruta, headers=self.h(usuario), **kw)
        return r.json() if r.status_code < 300 and r.content else None

    def ir_a(self, d: date, hora: int):
        """Mueve el reloj del sistema a la fecha/hora simulada."""
        objetivo = datetime(d.year, d.month, d.day, hora, self.r.randint(0, 59))
        fijar_desfase(objetivo - datetime.now(_ZONA).replace(tzinfo=None))

    def dni(self) -> str:
        while True:
            v = str(self.r.choice([4, 7])) + "".join(str(self.r.randint(0, 9)) for _ in range(7))
            if v not in self.dni_usados:
                self.dni_usados.add(v)
                return v

    def imei(self) -> str:
        base = [self.r.randint(0, 9) for _ in range(14)]
        total = 0
        for i, n in enumerate(reversed(base)):
            if i % 2 == 0:
                n *= 2
                n = n - 9 if n > 9 else n
            total += n
        return "".join(map(str, base)) + str((10 - total % 10) % 10)

    def identificador(self, tipo: str) -> str:
        if tipo == "IMEI":
            return self.imei()
        if tipo == "PLACA":
            return f"{self.r.randint(1000, 9999)}-{self.r.choice('ABCDEFGHJKLMNPRSTUVWXYZ')}{self.r.choice('ABCDEFGHJKLMNPRSTUVWXYZ')}"
        return "".join(self.r.choice("ABCDEFGHJKLMNPQRSTUVWXYZ0123456789") for _ in range(10))

    def metodo(self) -> dict:
        x = self.r.random()
        if x < 0.68:
            return {"metodo_pago": "EFECTIVO"}
        if x < 0.9:
            return {"metodo_pago": "YAPE", "referencia": str(self.r.randint(10_000_000, 99_999_999))}
        return {"metodo_pago": "TRANSFERENCIA", "referencia": f"BCP-{self.r.randint(100000, 999999)}"}

    # ------------------------------------------------------------------ preparación
    def preparar(self):
        with SessionLocal() as db:
            seed_basico(db)
            admin = db.scalar(select(Usuario).join(Rol).where(Rol.es_sistema.is_(True)).order_by(Usuario.id))
            self.tokens["admin"] = crear_token(admin.id, admin.token_version)

        empresa = self.api("GET", "/configuracion/empresa")
        if not empresa.get("ruc"):
            self.api("PUT", "/configuracion/empresa", json={**empresa, "ruc": "20601234567",
                     "direccion": empresa.get("direccion") or "Av. Túpac Amaru 4520, Comas, Lima",
                     "telefono": empresa.get("telefono") or "01 555 1234", "email": empresa.get("email") or None})
        self.api("PUT", "/configuracion/parametros", json={"whatsapp_activo": "true"})
        sucursales = self.api("GET", "/sucursales")
        if not any(s["codigo"] == "NORTE" for s in sucursales):
            self.api("POST", "/sucursales", json={"codigo": "NORTE", "nombre": "Sucursal Norte", "direccion": "Av. Universitaria 8820",
                     "distrito": "Los Olivos", "provincia": "Lima", "departamento": "Lima", "telefono": "01 555 9876",
                     "serie_boleta": "B002", "serie_factura": "F002"})

        catalogo = self.api("GET", "/permisos/catalogo")
        todos = {a["codigo"]: a["id"] for m in catalogo for a in m["acciones"]}
        roles = {r["nombre"]: r for r in self.api("GET", "/roles")}
        for nombre, codigos in PERMISOS_ROL.items():
            ids = [i for c, i in todos.items() if (c not in NO_GERENTE if codigos is None else c in codigos)]
            if nombre in roles:
                continue
            roles[nombre] = self.api("POST", "/roles", json={"nombre": nombre, "descripcion": f"{nombre} (demostración)",
                                                             "permiso_ids": ids})
        principal = next(s for s in self.api("GET", "/sucursales") if s["codigo"] != "NORTE")
        with SessionLocal() as db:
            for username, (nombre, rol, dni) in USUARIOS_DEMO.items():
                u = db.scalar(select(Usuario).where(Usuario.username == username))
                if u is None:
                    u = Usuario(username=username, dni=dni, nombre_completo=nombre, rol_id=roles[rol]["id"],
                                sucursal_id=principal["id"], password_hash=hash_password(PIN_DEMO))
                    u.sedes = [db.get(Sucursal, principal["id"])]
                    db.add(u)
                u.debe_cambiar_password = False
                db.flush()
                self.tokens[username] = crear_token(u.id, u.token_version)
            db.commit()
        self.categorias = {c["nombre"]: c for c in self.api("GET", "/categorias")}
        self.productos = {p["nombre"]: p for p in self.api("GET", "/productos-prestamo")}

    def crear_clientes(self):
        """Registra la mayoría al inicio; los últimos 6 se registran durante la simulación (clientes nuevos)."""
        self.clientes = []
        self.pendientes_registro = list(enumerate(NOMBRES))[-8:-2]
        for i, (nombres, ap, am, sexo) in enumerate(NOMBRES):
            if (i, NOMBRES[i]) in self.pendientes_registro:
                continue
            self.clientes.append(self.registrar_cliente(i, nombres, ap, am, sexo))
        self.empresa_cliente = self.api("POST", "/clientes", usuario="cajero1", json={
            "tipo_documento": "RUC", "numero_documento": "20512345678", "razon_social": "Inversiones Ferreteras Lima SAC",
            "telefono": "014567890", "direccion": "Av. Argentina 1520", "distrito": "Cercado de Lima"})
        for c, motivo in ((self.clientes[-1], "Intentó empeñar un celular con reporte de robo"),
                          (self.clientes[-2], "Documento de identidad adulterado")):
            self.api("POST", f"/clientes/{c['id']}/lista-negra", usuario="gerente1", json={"en_lista_negra": True, "motivo": motivo})
        self.buenos = [c for c in self.clientes[:-2]]

    def registrar_cliente(self, i: int, nombres: str, ap: str, am: str, sexo: str) -> dict:
        if True:
            datos = {
                "tipo_documento": "DNI", "numero_documento": self.dni(), "nombres": nombres, "apellido_paterno": ap,
                "apellido_materno": am, "sexo": sexo, "fecha_nacimiento": f"{self.r.randint(1965, 2003)}-{self.r.randint(1, 12):02d}-{self.r.randint(1, 28):02d}",
                "telefono": None if i == 7 else f"9{self.r.randint(10_000_000, 99_999_999)}",
                "direccion": f"Jr. {self.r.choice(['Los Pinos', 'Las Flores', 'Huáscar', 'Grau', 'Bolognesi', 'Sucre'])} {self.r.randint(100, 999)}",
                "distrito": self.r.choice(DISTRITOS), "provincia": "Lima", "departamento": "Lima",
                "ocupacion": self.r.choice(OCUPACIONES), "ingreso_mensual": str(self.r.choice([1200, 1500, 1800, 2200, 2800, 3500])),
                "limite_credito": str(self.r.choice([3000, 5000, 8000])) if i % 3 == 0 else None,
                "referencias": [{"nombre": f"{self.r.choice(['María', 'Juan', 'Rosa', 'Luis'])} {ap}", "parentesco": self.r.choice(["Hermano(a)", "Esposo(a)", "Madre", "Primo(a)"]),
                                 "telefono": f"9{self.r.randint(10_000_000, 99_999_999)}"}],
            }
            return self.api("POST", "/clientes", usuario="cajero1", json=datos)

    # ------------------------------------------------------------------ operaciones de un día
    def abrir_caja(self):
        if not self.api("GET", "/caja/actual", usuario="cajero1"):
            self.api("POST", "/caja/abrir", usuario="cajero1", json={"monto_apertura": "15000"})

    def cerrar_caja(self, hoy: date):
        caja = self.api("GET", "/caja/actual", usuario="cajero1")
        if not caja:
            return
        esperado = Decimal(caja["resumen"]["efectivo_esperado"])
        contado = esperado - (Decimal(self.r.choice([5, 10, 20])) if self.r.random() < 0.06 else 0)
        restante, detalle = contado, {}
        for den in ("200", "100", "50", "20", "10", "5", "2", "1", "0.50", "0.20", "0.10"):
            n = int(restante // Decimal(den))
            if n:
                detalle[den] = n
                restante -= Decimal(den) * n
        otros = {m["metodo"]: {"contado": m["neto"], "verificados": [x["id"] for x in caja["movimientos"] if x["metodo_pago"] == m["metodo"]]}
                 for m in caja["resumen"]["por_metodo"] if not m["es_efectivo"]}
        self.api("POST", "/caja/cerrar", usuario="cajero1", json={
            "efectivo_contado": str(contado), "detalle_arqueo": detalle, "conteo_metodos": otros,
            "observaciones": "Faltante por vuelto mal entregado" if contado != esperado else None})
        self.contador["cajas cerradas"] += 1

    def nuevo_empeno(self, hoy: date, dia: int):
        cliente = self.r.choice(self.buenos)
        n = 2 if self.r.random() < 0.15 else 1
        articulos, cat_ok = [], True
        for _ in range(n):
            cat_nombre, desc, marca, modelo, tipo, tmin, tmax = self.r.choice(CATALOGO)
            categoria = next((c for nombre, c in self.categorias.items() if nombre.lower().startswith(cat_nombre.lower()[:6])), None)
            if categoria is None:
                cat_ok = False
                break
            articulos.append({"categoria_id": categoria["id"], "descripcion": desc, "marca": marca, "modelo": modelo,
                              "tipo_identificador": tipo, "serie": self.identificador(tipo),
                              "estado_conservacion": self.r.choice(["BUENO", "BUENO", "REGULAR", "NUEVO"]),
                              "accesorios": self.r.choice([None, "Cargador", "Caja y cargador", "Funda"]),
                              "valor_tasacion": str(self.r.randrange(tmin, tmax, 10))})
        if not cat_ok:
            return
        maximo = sum(Decimal(a["valor_tasacion"]) * Decimal(next(c for c in self.categorias.values() if c["id"] == a["categoria_id"])["porcentaje_prestamo"]) / 100
                     for a in articulos)
        monto = (maximo * Decimal(self.r.choice(["1", "0.9", "0.8", "0.7"]))).quantize(Decimal("1"))
        e = self.intentar("POST", "/empenos", usuario="cajero1", json={
            "cliente_id": cliente["id"], "articulos": articulos, "monto_prestamo": str(monto), **{"metodo_desembolso": "EFECTIVO"}})
        if not e:
            return
        self.contador["empeños"] += 1
        x = self.r.random()
        perfil = "desempeña" if x < 0.42 else "refrenda" if x < 0.72 else "abona" if x < 0.84 else "abandona"
        self.plan_empenos[e["id"]] = {"perfil": perfil, "refrendos": 0, "dia_pago": dia + self.r.randint(8, max(9, e["plazo_dias"] - 2))}

    def atender_empenos(self, hoy: date, dia: int):
        for eid, plan in list(self.plan_empenos.items()):
            e = self.intentar("GET", f"/empenos/{eid}", usuario="cajero1")
            if not e or e["estado"] not in ("VIGENTE", "VENCIDO"):
                self.plan_empenos.pop(eid, None)
                continue
            liq = e["liquidacion"]
            vence_en = (date.fromisoformat(e["fecha_vencimiento"]) - hoy).days
            if plan["perfil"] == "abandona":
                continue
            pago = None
            if plan["perfil"] == "desempeña" and dia >= plan["dia_pago"]:
                pago = {"monto_capital": e["capital_pendiente"]}
            elif plan["perfil"] in ("refrenda", "abona") and (vence_en <= 2 or (e["estado"] == "VENCIDO" and self.r.random() < 0.5)):
                if plan["refrendos"] >= self.r.choice([1, 2, 3]):
                    pago = {"monto_capital": e["capital_pendiente"]}
                else:
                    abono = Decimal(e["capital_pendiente"]) * Decimal("0.3") if plan["perfil"] == "abona" else 0
                    pago = {"monto_capital": str(Decimal(abono).quantize(Decimal("1")))}
                    plan["refrendos"] += 1
            if pago is None:
                continue
            if Decimal(liq["mora"]) > 0 and self.r.random() < 0.3:
                pago |= {"descuento": liq["mora"], "motivo_descuento": "Cliente frecuente: se condona la mora"}
                usuario = "gerente1"  # el gerente tiene permiso de descuento
                self.abrir_caja_de(usuario)
            else:
                usuario = "cajero1"
            if self.intentar("POST", f"/empenos/{eid}/pagos", usuario=usuario, json={**pago, **self.metodo()}):
                self.contador["pagos de empeño"] += 1

    def abrir_caja_de(self, usuario: str):
        if not self.api("GET", "/caja/actual", usuario=usuario):
            self.api("POST", "/caja/abrir", usuario=usuario, json={"monto_apertura": "500"})

    def nuevo_prestamo(self, dia: int):
        cliente = self.r.choice(self.buenos)
        opcion = self.r.random()
        if opcion < 0.6:
            prod, monto, cuotas, frec = self.productos.get("Préstamo personal"), self.r.choice([800, 1200, 1500, 2000, 3000]), self.r.choice([4, 6, 8]), self.r.choice(["MENSUAL", "QUINCENAL"])
            extra = {}
        elif opcion < 0.85:
            prod, monto, cuotas, frec = self.productos.get("Préstamo diario / semanal"), self.r.choice([300, 500, 800]), self.r.choice([4, 6, 8]), "SEMANAL"
            extra = {}
        else:
            prod, monto, cuotas, frec = self.productos.get("Préstamo comercial"), self.r.choice([3000, 5000, 8000]), self.r.choice([6, 10, 12]), "MENSUAL"
            aval = self.r.choice([c for c in self.buenos if c["id"] != cliente["id"]])
            extra = {"tipo_garantia": "AVAL", "avales": [{"numero_documento": aval["numero_documento"], "nombre": aval["nombre_completo"],
                                                          "telefono": aval["telefono"], "relacion": "Amigo(a)"}]}
        if prod is None:
            return
        p = self.intentar("POST", "/prestamos", usuario="cajero1", json={
            "cliente_id": cliente["id"], "producto_id": prod["id"], "monto": str(monto), "numero_cuotas": cuotas,
            "frecuencia": frec, "proposito": self.r.choice(["Capital de trabajo", "Compra de mercadería", "Gastos de salud", "Estudios"]),
            "ingreso_mensual": "2500", "gastos_mensuales": "1200", **extra})
        if not p:
            return
        self.contador["préstamos"] += 1
        if self.r.random() < 0.08:
            self.api("POST", f"/prestamos/{p['id']}/rechazar", usuario="gerente1", json={"motivo": "Capacidad de pago insuficiente"})
            return
        self.api("POST", f"/prestamos/{p['id']}/aprobar", usuario="gerente1", json={})
        if self.intentar("POST", f"/prestamos/{p['id']}/desembolsar", usuario="cajero1", json={"metodo_pago": "EFECTIVO"}):
            x = self.r.random()
            perfil = "puntual" if x < 0.6 else "tardio" if x < 0.85 else "moroso"
            self.plan_prestamos[p["id"]] = {"perfil": perfil, "paga_hasta": self.r.randint(1, max(1, cuotas // 2)), "pagadas": 0}

    def atender_prestamos(self):
        for pid, plan in list(self.plan_prestamos.items()):
            p = self.intentar("GET", f"/prestamos/{pid}", usuario="cajero1")
            if not p or p["estado"] != "VIGENTE":
                self.plan_prestamos.pop(pid, None)
                continue
            d = p["deuda"]
            if plan["perfil"] == "moroso" and plan["pagadas"] >= plan["paga_hasta"]:
                continue
            debe_pagar = (d["cuotas_vencidas"] and (plan["perfil"] != "tardio" or d["dias_atraso"] >= 6))
            if not debe_pagar:
                continue
            if self.r.random() < 0.05:
                cuerpo = {"tipo": "CANCELACION"}
            else:
                cuerpo = {"monto": d["total_vencido"]}
            if self.intentar("POST", f"/prestamos/{pid}/pagos", usuario="cajero1", json={**cuerpo, **self.metodo()}):
                plan["pagadas"] += 1
                self.contador["pagos de préstamo"] += 1

    def comercial(self, hoy: date, dia: int):
        # El gerente fija precio a los remates que llegaron al inventario
        for p in self.api("GET", "/inventario", usuario="gerente1", params={"estado": "POR_PRECIAR", "tamano": 50})["items"]:
            if self.r.random() < 0.8:
                venta = (Decimal(p["precio_venta"] or p["costo"]) * Decimal(self.r.choice(["0.9", "1", "1.1"]))).quantize(Decimal("1"))
                self.intentar("PUT", f"/inventario/{p['id']}", usuario="gerente1", json={
                    "descripcion": p["descripcion"], "marca": p["marca"], "modelo": p["modelo"], "tipo_identificador": p["tipo_identificador"],
                    "serie": p["serie"], "estado_conservacion": p["estado_conservacion"], "ubicacion": self.r.choice(["Vitrina 1", "Vitrina 2", "Almacén"]),
                    "precio_venta": str(max(venta, Decimal(p["costo"]) + 50)), "precio_minimo": str(Decimal(p["costo"]) + 20)})
        disponibles = self.api("GET", "/inventario", usuario="cajero1", params={"estado": "DISPONIBLE", "tamano": 50})["items"]
        if disponibles and self.r.random() < 0.45:
            p = self.r.choice(disponibles)
            precio = max(Decimal(p["precio_minimo"] or p["precio_venta"]), Decimal(p["precio_venta"]) * Decimal(self.r.choice(["1", "0.95"]))).quantize(Decimal("0.1"))
            cliente = self.r.choice(self.buenos + [None, None])
            if self.intentar("POST", "/ventas", usuario="cajero1", json={
                    "cliente_id": cliente["id"] if cliente else None, "lineas": [{"producto_id": p["id"], "precio": str(precio)}], **self.metodo()}):
                self.contador["ventas"] += 1
        elif disponibles and self.r.random() < 0.12:
            p = self.r.choice(disponibles)
            a = self.intentar("POST", "/apartados", usuario="cajero1", json={
                "cliente_id": self.r.choice(self.buenos)["id"], "lineas": [{"producto_id": p["id"], "precio": p["precio_venta"]}],
                "pago_inicial": str((Decimal(p["precio_venta"]) * Decimal("0.3")).quantize(Decimal("1"))), "metodo_pago": "EFECTIVO"})
            if a:
                self.apartados.append(a["id"])
                self.contador["apartados"] += 1
        for aid in list(self.apartados):
            a = self.intentar("GET", f"/apartados/{aid}", usuario="cajero1")
            if not a or a["estado"] != "VIGENTE":
                self.apartados.remove(aid)
                continue
            if a["vencido"] and self.r.random() < 0.5:
                self.intentar("POST", f"/apartados/{aid}/cancelar", usuario="gerente1", json={"motivo": "No completó el pago en el plazo"})
            elif self.r.random() < 0.25:
                monto = min(Decimal(a["saldo"]), (Decimal(a["total"]) * Decimal("0.35")).quantize(Decimal("1")))
                self.intentar("POST", f"/apartados/{aid}/abonos", usuario="cajero1", json={"monto": str(monto), "metodo_pago": "EFECTIVO"})
        if self.r.random() < 0.1:
            cat_nombre, desc, marca, modelo, tipo, tmin, tmax = self.r.choice(CATALOGO[:18])
            categoria = next(c for nombre, c in self.categorias.items() if nombre.lower().startswith(cat_nombre.lower()[:6]))
            costo = self.r.randrange(tmin // 2, tmax // 2, 10)
            if self.intentar("POST", "/compras", usuario="cajero1", json={"cliente_id": self.r.choice(self.buenos)["id"], "articulos": [{
                    "categoria_id": categoria["id"], "descripcion": desc, "marca": marca, "modelo": modelo, "tipo_identificador": tipo,
                    "serie": self.identificador(tipo), "estado_conservacion": "BUENO", "precio_compra": str(costo),
                    "precio_venta": str(int(costo * 1.6))}], "metodo_pago": "EFECTIVO"}):
                self.contador["compras"] += 1

    def gastos(self, hoy: date):
        fijos = [("Alquiler", "Alquiler del local", 1800, False), ("Sueldos", "Planilla del personal", 2600, False),
                 ("Servicios", "Recibo de luz", self.r.randint(180, 260), True), ("Servicios", "Recibo de agua", self.r.randint(60, 95), True),
                 ("Servicios", "Internet y telefonía", 120, True), ("Útiles y suministros", "Papel térmico y útiles", self.r.randint(40, 90), True)]
        for cat, desc, monto, desde_caja in fijos:
            extra = {"metodo_pago": "EFECTIVO"} if desde_caja else {"metodo_pago": "TRANSFERENCIA", "referencia": f"OP-{self.r.randint(1000, 9999)}"}
            if self.intentar("POST", "/gastos", usuario="cajero1", json={"categoria": cat, "descripcion": f"{desc} {hoy:%m/%Y}",
                                                                          "monto": str(monto), "desde_caja": desde_caja, **extra}):
                self.contador["gastos"] += 1

    # ------------------------------------------------------------------ escenarios garantizados
    def escenarios(self, d: date, dia: int):
        """Fuerza situaciones que conviene poder probar siempre, sin depender del azar."""
        faltan = self.dias - dia
        if self.pendientes_registro and faltan in (100, 75, 50, 25, 12, 4, 3, 2):
            i, (nombres, ap, am, sexo) = self.pendientes_registro.pop(0)
            nuevo = self.registrar_cliente(i, nombres, ap, am, sexo)
            self.clientes.append(nuevo)
            self.buenos.append(nuevo)
        hechos = self.__dict__.setdefault("hechos", {})
        if 36 <= faltan <= 42 and hechos.get("gracia", 0) < 3:  # hoy estarán en periodo de gracia (plazo 30 + gracia 15)
            hechos["gracia"] = hechos.get("gracia", 0) + 1
            self.empeno_fijo("Laptops", "Laptop Asus VivoBook 15", "Asus", "SERIE", 1300)
        if 23 <= faltan <= 27 and hechos.get("por_vencer", 0) < 3:  # vencen en los próximos días
            hechos["por_vencer"] = hechos.get("por_vencer", 0) + 1
            self.empeno_fijo("Celulares", "Celular Motorola Moto G84", "Motorola", "IMEI", 900)
        clave = "moroso1" if faltan <= 55 and "moroso1" not in hechos else "moroso2" if faltan <= 48 and "moroso2" not in hechos else None
        if clave:  # préstamos que dejan de pagar: atrasados con mora
            hechos[clave] = True
            prod = self.productos.get("Préstamo diario / semanal")
            cliente = self.buenos[faltan % len(self.buenos)]
            p = self.intentar("POST", "/prestamos", usuario="cajero1", json={
                "cliente_id": cliente["id"], "producto_id": prod["id"], "monto": "600", "numero_cuotas": 8, "frecuencia": "SEMANAL"})
            if p:
                self.api("POST", f"/prestamos/{p['id']}/aprobar", usuario="gerente1", json={})
                self.intentar("POST", f"/prestamos/{p['id']}/desembolsar", usuario="cajero1", json={"metodo_pago": "EFECTIVO"})
                self.plan_prestamos[p["id"]] = {"perfil": "moroso", "paga_hasta": 2, "pagadas": 0}
                self.contador["préstamos"] += 1
        if faltan <= 3 and "solicitudes" not in hechos:  # una solicitud por aprobar y otra aprobada por desembolsar
            hechos["solicitudes"] = True
            prod = self.productos.get("Préstamo personal")
            for i, aprobar in enumerate((False, True)):
                p = self.intentar("POST", "/prestamos", usuario="cajero1", json={
                    "cliente_id": self.buenos[i + 3]["id"], "producto_id": prod["id"], "monto": "1500", "numero_cuotas": 6,
                    "frecuencia": "MENSUAL", "proposito": "Ampliación de negocio", "ingreso_mensual": "2800", "gastos_mensuales": "1100"})
                if p and aprobar:
                    self.api("POST", f"/prestamos/{p['id']}/aprobar", usuario="gerente1", json={})
        if faltan <= 40 and "apartado" not in hechos:  # apartado que nadie completa: hoy estará vencido
            hechos["apartado"] = True
            disponibles = self.api("GET", "/inventario", usuario="cajero1", params={"estado": "DISPONIBLE", "tamano": 20})["items"]
            if disponibles:
                p = disponibles[0]
                if self.intentar("POST", "/apartados", usuario="cajero1", json={
                        "cliente_id": self.buenos[5]["id"], "lineas": [{"producto_id": p["id"], "precio": p["precio_venta"]}],
                        "pago_inicial": str((Decimal(p["precio_venta"]) * Decimal("0.25")).quantize(Decimal("1"))), "metodo_pago": "EFECTIVO"}):
                    self.contador["apartados"] += 1

    def empeno_fijo(self, cat_nombre: str, desc: str, marca: str, tipo: str, tasacion: int):
        categoria = next(c for nombre, c in self.categorias.items() if nombre.lower().startswith(cat_nombre.lower()[:6]))
        e = self.intentar("POST", "/empenos", usuario="cajero1", json={
            "cliente_id": self.r.choice(self.buenos)["id"], "monto_prestamo": str(int(tasacion * float(categoria["porcentaje_prestamo"]) / 100)),
            "articulos": [{"categoria_id": categoria["id"], "descripcion": desc, "marca": marca, "tipo_identificador": tipo,
                           "serie": self.identificador(tipo), "estado_conservacion": "BUENO", "valor_tasacion": str(tasacion)}]})
        if e:
            self.plan_empenos[e["id"]] = {"perfil": "abandona", "refrendos": 0, "dia_pago": 0}
            self.contador["empeños"] += 1

    # ------------------------------------------------------------------ simulación
    def ejecutar(self):
        print("Preparando usuarios, roles y configuración…")
        self.preparar()
        hoy_real = datetime.now(_ZONA).date()
        inicio = hoy_real - timedelta(days=self.dias)
        self.ir_a(inicio, 9)
        self.crear_clientes()
        mes_gastos = None
        for dia in range(self.dias + 1):
            d = inicio + timedelta(days=dia)
            if d.weekday() == 6 and d != hoy_real:  # domingo cerrado
                continue
            self.ir_a(d, 9)
            self.abrir_caja()
            self.api("GET", "/empenos", usuario="cajero1", params={"tamano": 1})  # actualiza vencidos y remates
            if (d.year, d.month) != mes_gastos and d.day >= 1:
                self.gastos(d)
                mes_gastos = (d.year, d.month)
            self.ir_a(d, 11)
            for _ in range(self.r.choice([0, 1, 1, 2, 2, 3])):
                self.nuevo_empeno(d, dia)
            self.atender_empenos(d, dia)
            self.ir_a(d, 13)
            if self.r.random() < 0.18:
                self.nuevo_prestamo(dia)
            self.atender_prestamos()
            self.ir_a(d, 16)
            self.comercial(d, dia)
            self.escenarios(d, dia)
            if d != hoy_real:
                self.ir_a(d, 19)
                self.cerrar_caja(d)
                for usuario in ("gerente1",):
                    caja = self.api("GET", "/caja/actual", usuario=usuario)
                    if caja:
                        otros = {m["metodo"]: {"contado": m["neto"]} for m in caja["resumen"]["por_metodo"] if not m["es_efectivo"]}
                        self.api("POST", "/caja/cerrar", usuario=usuario, json={"efectivo_contado": caja["resumen"]["efectivo_esperado"], "conteo_metodos": otros})
            if dia % 15 == 0:
                print(f"  {d:%d/%m/%Y} · " + ", ".join(f"{k}: {v}" for k, v in self.contador.items()))
        fijar_desfase(timedelta(0))
        self.api("GET", "/empenos", usuario="cajero1", params={"tamano": 1})
        r = self.api("POST", "/notificaciones/generar", usuario="cajero1")
        print(f"Recordatorios de WhatsApp generados: {r['creadas']}")
        print("Listo · " + ", ".join(f"{k}: {v}" for k, v in self.contador.items()))
        print("Usuarios de demostración (DNI): " + ", ".join(f"{u} ({d[2]})" for u, d in USUARIOS_DEMO.items())
              + " · PIN en app/demo.py, PIN_DEMO.")
        print("La caja de cajero1 quedó abierta con las operaciones de hoy.")


def main():
    parser = argparse.ArgumentParser(description="Carga datos de demostración simulando la operación del negocio")
    parser.add_argument("--dias", type=int, default=150, help="Días de historia a simular (por defecto 150)")
    parser.add_argument("--semilla", type=int, default=2026, help="Semilla para datos reproducibles")
    parser.add_argument("--forzar", action="store_true", help="Agregar datos aunque la base ya tenga clientes")
    args = parser.parse_args()
    if settings.ENVIRONMENT == "production":
        sys.exit("No se cargan datos de demostración en producción (ENVIRONMENT=production).")
    with SessionLocal() as db:
        clientes = db.scalar(select(func.count()).select_from(Cliente)) or 0
    if clientes and not args.forzar:
        sys.exit(f"La base ya tiene {clientes} clientes. Use --forzar si de verdad quiere agregar datos de demostración.")
    try:
        Demo(args.dias, args.semilla).ejecutar()
    finally:
        fijar_desfase(timedelta(0))


if __name__ == "__main__":
    main()
