from pydantic_settings import BaseSettings, SettingsConfigDict

CLAVE_POR_DEFECTO = "cambiar-esta-clave-en-produccion"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    APP_NAME: str = "Empeños y Préstamos G&V"
    ENVIRONMENT: str = "development"  # development | production
    DATABASE_URL: str = "mysql+pymysql://gyv:gyv@localhost:3306/gyv?charset=utf8mb4"
    # Conexiones por proceso (worker). Tamaño + extra debe cubrir los 40 hilos que FastAPI usa para endpoints síncronos.
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 30
    DB_POOL_TIMEOUT: int = 30
    # Peticiones atendidas a la vez por proceso; debe ser menor que DB_POOL_SIZE + DB_MAX_OVERFLOW (ver core/limite.py).
    # Las demás esperan en cola hasta ESPERA_MAXIMA_COLA segundos y luego reciben 503. 0 = sin límite.
    MAX_PETICIONES_SIMULTANEAS: int = 30
    ESPERA_MAXIMA_COLA: int = 30

    SECRET_KEY: str = CLAVE_POR_DEFECTO
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 480  # un turno de 8 horas
    CORS_ORIGINS: list[str] = ["http://localhost:5173"]

    UPLOAD_DIR: str = "uploads"
    MAX_UPLOAD_MB: int = 5
    TIMEZONE: str = "America/Lima"

    # Solo se usan al crear el primer administrador (seed), o al asignarle DNI y PIN si aún no los tiene.
    # Se ingresa con DNI (8 dígitos) y PIN (6 dígitos); el PIN se pide cambiar en el primer ingreso.
    ADMIN_USERNAME: str = "admin"
    ADMIN_DNI: str = "12345678"
    ADMIN_PIN: str = "482915"
    # Primer usuario con el rol Desarrollador (opcional): el seed lo crea si se definen los dos y aún no hay
    # ningún desarrollador. Después, solo otro desarrollador puede asignar ese rol.
    DEV_DNI: str = ""
    DEV_PIN: str = ""

    # Intentos fallidos de PIN antes de bloquear la cuenta por MINUTOS_BLOQUEO_LOGIN
    MAX_INTENTOS_LOGIN: int = 3

    # WhatsApp Cloud API (Meta). Secretos: solo por variables de entorno, nunca en la base de datos
    WHATSAPP_TOKEN: str = ""
    WHATSAPP_PHONE_NUMBER_ID: str = ""
    WHATSAPP_API_VERSION: str = "v21.0"

    # Clave con la que se cifran en la base de datos el certificado digital y la clave SOL (emisión directa a
    # SUNAT). Vacía = se deriva de SECRET_KEY. Si cambia, hay que volver a cargar el certificado y la clave SOL.
    CLAVE_CIFRADO: str = ""
    MINUTOS_BLOQUEO_LOGIN: int = 15

    # Redis: mensajes en vivo entre procesos (API, worker), caché y límites. Vacío = todo en memoria del proceso
    # (válido para desarrollo con un solo proceso). Ej.: redis://redis:6379/0
    REDIS_URL: str = ""
    # Intentos de login fallidos permitidos por IP en la ventana (además del bloqueo por usuario)
    MAX_FALLOS_LOGIN_IP: int = 20
    MINUTOS_VENTANA_LOGIN_IP: int = 15
    # Tiempo que una solicitud de autorización a supervisor sigue vigente
    SEGUNDOS_AUTORIZACION: int = 300


settings = Settings()

# El sistema usa SQLAlchemy síncrono: si la URL trae un driver async, se usa su equivalente síncrono
for _async, _sync in (("+aiomysql", "+pymysql"), ("+asyncmy", "+pymysql"), ("+aiosqlite", "")):
    if _async in settings.DATABASE_URL:
        settings.DATABASE_URL = settings.DATABASE_URL.replace(_async, _sync)

if settings.ENVIRONMENT == "production" and settings.SECRET_KEY == CLAVE_POR_DEFECTO:
    raise RuntimeError("Defina SECRET_KEY en el entorno antes de ejecutar en producción.")
