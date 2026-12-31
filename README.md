# Empeños y Préstamos G&V: backend

API del sistema de gestión de empeños, préstamos y venta de artículos. Hecha con **FastAPI**, **SQLAlchemy 2**,
**Alembic** y **MySQL**, con **Redis** para los eventos en vivo y emisión **directa a SUNAT**.

El frontend está en un repositorio aparte (`prestamosgv_frontend`) y se comunica con esta API por `/api/v1`.

## Contenido

- [Módulos](#módulos)
- [Requisitos](#requisitos)
- [Desarrollo local](#desarrollo-local)
- [Variables de entorno](#variables-de-entorno)
- [Usuarios iniciales](#usuarios-iniciales)
- [Base de datos y migraciones](#base-de-datos-y-migraciones)
- [Tests](#tests)
- [Producción con Docker](#producción-con-docker)
- [Facturación electrónica (SUNAT)](#facturación-electrónica-sunat)
- [En vivo: WebSocket y Redis](#en-vivo-websocket-y-redis)
- [Estructura](#estructura)
- [Tareas frecuentes](#tareas-frecuentes)

## Módulos

| Módulo | Incluye |
|---|---|
| Seguridad | Ingreso con **DNI + PIN de 6 dígitos** (sin secuencias, repetidos ni parte del DNI). Bloqueo de 15 min tras 3 fallos, límite de intentos por IP y cambio obligatorio del PIN temporal. Al cambiar el PIN o desactivar al usuario se cierran sus sesiones |
| Roles y permisos | Roles con nombre libre y matriz de permisos por módulo. **Administrador** y **Desarrollador** son roles de sistema |
| Rol Desarrollador | Tiene todo lo del administrador más el apartado Desarrollador y la auditoría, que son exclusivos suyos. Solo otro desarrollador puede asignar ese rol o modificar a sus usuarios. Siempre debe quedar al menos un desarrollador activo |
| Usuarios | Alta con DNI y PIN temporal, sedes de trabajo, restablecer PIN, desbloquear y desactivar. El **borrado definitivo** es solo para el desarrollador y solo si el usuario no registró operaciones |
| Sedes | Cada sede ve y opera solo sus datos; los clientes son comunes. La sede se elige con la cabecera `X-Sede`, que el servidor valida. Con el permiso «Trabajar en todas las sedes» hay además una vista de consulta de todas |
| Clientes | DNI, CE, RUC o pasaporte; referencias, fotos de documento y firma, lista negra y baja lógica |
| Empeños | Varios artículos por contrato, tasación, refrendo, abono, desempeño, anulación y fotos. Interés simple por días con mora y gracia. Paso automático a remate y entrega voluntaria |
| Préstamos | Solicitud → aprobación → desembolso → cobranza; cuotas fijas (método francés o flat), evaluación A–E, avales o garantía, mora con tolerancia, condonación con autorización y cancelación anticipada |
| Caja | Apertura por turno, movimientos automáticos y manuales, cierre con arqueo por denominación |
| Comercial | Inventario de piezas únicas, punto de venta, apartados con abonos, compras con verificación de serie o IMEI, gastos y resultado del periodo |
| IGV | Cada sede se configura como gravada o exonerada (Ley de la Amazonía, Ley 27037), y cada **venta** o **apartado** puede elegir otra afectación |
| Facturación electrónica | Boletas, facturas y notas de crédito emitidas **directamente a SUNAT**, sin OSE ni proveedores ([detalle](#facturación-electrónica-sunat)) |
| Documentos PDF | Contratos, **declaración jurada de origen** (empeños, préstamos y compras), cronogramas, tickets para ticketera de 58/80 mm, etiquetas y actas |
| Recordatorios WhatsApp | Vencimientos de empeños, cuotas y apartados. Modo ENLACE (gratis, con un clic) o API (WhatsApp Cloud API) |
| Reportes | Resultados, cartera, morosidad, flujo de caja y mejores clientes, exportables a Excel |
| Desarrollador | Activar o desactivar apartados del menú y de Configuración, marcarlos (Nuevo, En desarrollo, Beta, Mantenimiento) y publicar un aviso para todos |
| Soporte | Tickets con imágenes adjuntas: todos los usuarios reportan y el desarrollador atiende |
| Auditoría | Bitácora de cada acción con usuario, IP y solo los campos que cambiaron |
| Tutorial | Guarda cuándo cada usuario vio el tutorial de bienvenida (`POST /auth/tutorial`) |
| En vivo | WebSocket con avisos, recarga automática de pantallas y autorización de supervisor a distancia |

Documentación interactiva de la API: `http://localhost:8000/api/docs`.

## Requisitos

- Python **3.13**
- MySQL 8 (en desarrollo también sirve SQLite)
- Redis 7: opcional en desarrollo y obligatorio con varios procesos

## Desarrollo local

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt
Copy-Item .env.example .env        # ajuste DATABASE_URL, SECRET_KEY, ADMIN_DNI, ADMIN_PIN…
.venv\Scripts\python -m alembic upgrade head
.venv\Scripts\python -m app.seed
.venv\Scripts\python -m uvicorn app.main:app --reload --port 8000
```

> Si el entorno virtual está un nivel arriba (`..\.venv`), use `..\.venv\Scripts\python.exe` en lugar de
> `.venv\Scripts\python`.

El frontend en desarrollo envía `/api` a `http://localhost:8005` por defecto. Use ese puerto o defina `API_URL`
en el frontend.

Para las tareas diarias (vencimientos, remates, recordatorios y bajas pendientes en SUNAT) se usa otro proceso:

```powershell
.venv\Scripts\python -m app.tareas
```

## Variables de entorno

Se leen de `.env`; `.env.example` trae todas con comentarios. **Nunca suba `.env` al repositorio.**

| Variable | Para qué |
|---|---|
| `ENVIRONMENT` | `development` o `production`. En producción la API no arranca con la `SECRET_KEY` por defecto, y el seed rechaza el `ADMIN_PIN` de ejemplo |
| `DATABASE_URL` | Conexión a la base, p. ej. `mysql+pymysql://usuario:clave@host:3306/base?charset=utf8mb4` |
| `SECRET_KEY` | Firma de las sesiones (JWT). Larga y aleatoria |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | Duración de la sesión (480 = un turno) |
| `CORS_ORIGINS` | Orígenes permitidos del frontend, en formato JSON |
| `UPLOAD_DIR`, `MAX_UPLOAD_MB` | Carpeta y tamaño máximo de las fotos y adjuntos |
| `ADMIN_USERNAME`, `ADMIN_DNI`, `ADMIN_PIN` | Administrador inicial que crea el seed |
| `DEV_DNI`, `DEV_PIN` | Desarrollador inicial (opcional) que crea el seed |
| `REDIS_URL` | Redis para eventos en vivo, caché y límites. Vacía = todo en memoria de un solo proceso |
| `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID` | Solo para el modo API de WhatsApp |
| `CLAVE_CIFRADO` | Clave para cifrar el certificado y la clave SOL. Vacía = se deriva de `SECRET_KEY` |
| `MAX_PETICIONES_SIMULTANEAS`, `DB_POOL_SIZE`, `DB_MAX_OVERFLOW` | Capacidad por proceso |
| `MYSQL_*`, `API_BIND`, `API_PORT` | Solo para Docker Compose |

## Usuarios iniciales

`python -m app.seed` es idempotente: carga permisos, roles, parámetros, categorías, métodos de pago y plantillas.

- Crea el **administrador** con `ADMIN_DNI` / `ADMIN_PIN` solo si la tabla de usuarios está vacía.
- Crea el **desarrollador** con `DEV_DNI` / `DEV_PIN` si ambos están definidos y aún no existe ningún desarrollador.
- Los dos deben cambiar el PIN en su primer ingreso y ven el tutorial de bienvenida.

En local el seed no corre solo: ejecútelo después de las migraciones. En Docker corre en cada arranque de la API.

## Base de datos y migraciones

```powershell
.venv\Scripts\python -m alembic upgrade head                              # aplicar pendientes
.venv\Scripts\python -m alembic current                                   # ver versión actual
.venv\Scripts\python -m alembic revision --autogenerate -m "descripcion"  # nueva migración
```

Revise siempre la migración generada antes de aplicarla en producción y haga un respaldo de la base.

### Datos de demostración

`python -m app.demo` simula unos 5 meses de operación usando la propia API. Hágalo en una base aparte:

```powershell
$env:DATABASE_URL = "sqlite:///./demo.db"; $env:UPLOAD_DIR = "demo_uploads"
.venv\Scripts\python -m alembic upgrade head
.venv\Scripts\python -m app.seed
.venv\Scripts\python -m app.demo
```

Opciones: `--dias 150`, `--semilla 2026`, `--forzar`. Se niega a correr con `ENVIRONMENT=production` o si ya hay
clientes. Crea los usuarios `gerente1`, `cajero1` y `valuador1` (DNI en `USUARIOS_DEMO` y PIN en `PIN_DEMO`, en
`app/demo.py`).

## Tests

```powershell
.venv\Scripts\python -m pytest
```

Usan SQLite en memoria y Redis simulado (`fakeredis`), así que no hace falta MySQL. Las respuestas de SUNAT también
se simulan.

`scripts/prueba_carga.py` lanza 50, 100 y 500 peticiones simultáneas contra una API levantada sobre una **copia**
de la base:

```powershell
.venv\Scripts\python scripts\prueba_carga.py http://127.0.0.1:8002 DNI PIN
```

## Producción con Docker

`docker-compose.yml` levanta MySQL 8.4, Redis, la API (2 workers) y el worker de tareas. Además crea la red
`gyv-red`, por la que el frontend llega a la API, así que **levante el backend antes que el frontend**.

```powershell
Copy-Item .env.example .env   # cambie TODAS las claves y complete la sección "Docker"
docker compose up -d --build
```

- Al arrancar, la API aplica las migraciones y corre el seed.
- La API se publica solo en el propio servidor (`127.0.0.1:8000`). Si el frontend va en otro servidor, use
  `API_BIND=0.0.0.0` y proteja el puerto con el firewall.
- Volúmenes: `gyv_mysql_data` (base) y `gyv_uploads` (fotos y adjuntos). `docker compose down` sin `-v` los
  conserva.
- Zona horaria: `America/Lima` en la API y en MySQL.

## Facturación electrónica (SUNAT)

Emisión directa como **SEE - Del Contribuyente**, sin OSE ni proveedores intermedios.

- XML UBL 2.1 firmado (XMLDSig) con el certificado digital de la empresa y enviado por SOAP. El CDR se guarda al
  momento.
- Boletas, facturas y notas de crédito. La anulación se hace por comunicación de baja o por resumen diario (hasta 7
  días). Se reintenta con el mismo número y XML.
- PDF propio con QR y descarga de XML y CDR.
- Operaciones gravadas o exoneradas, según la sede, la venta o el apartado, con su leyenda.
- El certificado (.pfx o .p12) y el usuario y clave SOL secundarios se cargan desde **Configuración → Impuestos y
  SUNAT**. Se guardan cifrados en la base (`CLAVE_CIFRADO`).
- Empiece en el entorno **beta** con el certificado de prueba que genera el sistema. Para producción, dese de alta
  como emisor electrónico y registre su certificado en SUNAT Operaciones en Línea.

El código está en `app/services/sunat/` (UBL, firma, cliente SOAP, certificado, cifrado e importe en letras) y en
`app/services/facturacion.py`.

## En vivo: WebSocket y Redis

- **WebSocket** `/api/v1/ws`: el token se envía en el primer mensaje, no en la URL, y la sesión se revalida cada
  25 s. Al confirmarse una operación se avisa qué datos recargar, sin enviar datos del negocio.
- **Autorización a distancia**: la solicitud de supervisor llega a los supervisores conectados de la sede. Es de
  un solo uso, queda ligada al registro y al monto, y vence en 5 minutos.
- **Redis** une los procesos de la API y el worker de tareas. También guarda la caché de parámetros, los intentos
  de login por IP y las autorizaciones. Sin `REDIS_URL` todo funciona en memoria, pero solo con un proceso.

## Estructura

```
app/
  api/          Rutas por módulo (auth, usuarios, roles, empenos, prestamos, ventas, comprobantes, desarrollo, soporte…)
  core/         Configuración, base de datos, seguridad, dependencias y límites
  models/       Modelos SQLAlchemy
  schemas/      Esquemas Pydantic de entrada y salida
  services/     Lógica de negocio (cálculos, caja, PDF, IGV, facturación, SUNAT, auditoría, tiempo real…)
  recursos/     Fuentes e imágenes de los PDF
  seed.py       Datos iniciales
  demo.py       Datos de demostración
  tareas.py     Worker de tareas diarias
alembic/        Migraciones
tests/          Pruebas (pytest)
scripts/        Prueba de carga
```

## Tareas frecuentes

- **Agregar un permiso:** añádalo en `app/services/catalogo_permisos.py`. El seed lo crea y aparece en la matriz
  de roles. Los exclusivos del desarrollador van en `EXCLUSIVOS_DESARROLLADOR`.
- **Agregar un parámetro:** añádalo a la lista de parámetros de `app/seed.py`. Aparece solo en Configuración,
  dentro del apartado de su grupo.
- **Empezar con la base vacía:** vacíe las tablas de operaciones (y, si quiere, las de usuarios, roles y permisos)
  y vuelva a correr `python -m app.seed`. Haga antes un respaldo: no se puede deshacer.
