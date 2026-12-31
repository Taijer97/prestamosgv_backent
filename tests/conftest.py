import os
import zlib
import tempfile

os.environ["DATABASE_URL"] = "sqlite://"
os.environ["UPLOAD_DIR"] = tempfile.mkdtemp(prefix="gyv_uploads_")
# Las pruebas no dependen del .env local: administrador y límites con valores fijos
os.environ.update({"ADMIN_USERNAME": "admin", "ADMIN_DNI": "12345678", "ADMIN_PIN": "482915", "REDIS_URL": "",
                   "DEV_DNI": "23456789", "DEV_PIN": "571938",
                   "MAX_PETICIONES_SIMULTANEAS": "30"})

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app import models  # noqa: E402,F401
from app.core.config import settings  # noqa: E402
from app.core.database import Base, get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import ejecutar  # noqa: E402
from app.services import almacen  # noqa: E402

API = "/api/v1"


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Sesion = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with Sesion() as s:
        ejecutar(s)
    yield Sesion
    engine.dispose()


@pytest.fixture()
def client(db_session):
    def _get_db():
        with db_session() as s:
            yield s

    app.dependency_overrides[get_db] = _get_db
    almacen.limpiar_memoria()  # caché, límites de login y autorizaciones son por prueba
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


PIN_PRUEBA = "135792"  # PIN de los usuarios que crean las pruebas
ADMIN = {"dni": settings.ADMIN_DNI, "pin": settings.ADMIN_PIN}  # autorización de supervisor con DNI y PIN


def dni_de(username: str) -> str:
    """DNI de 8 dígitos fijo para cada usuario de prueba (así se puede ingresar con su nombre)."""
    return f"{zlib.crc32(username.encode()) % 10**8:08d}"


def login(client, username=None, pin=None) -> dict:
    """Ingresa con DNI y PIN. Sin argumentos, como administrador; con username, como un usuario de prueba."""
    dni = dni_de(username) if username else settings.ADMIN_DNI
    r = client.post(f"{API}/auth/login", json={"dni": dni, "pin": pin or (PIN_PRUEBA if username else settings.ADMIN_PIN)})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture()
def admin(client):
    return login(client)


def login_dev(client) -> dict:
    """Ingresa como el desarrollador que crea el seed (único rol con Desarrollador y Auditoría)."""
    r = client.post(f"{API}/auth/login", json={"dni": settings.DEV_DNI, "pin": settings.DEV_PIN})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture()
def dev(client):
    return login_dev(client)
