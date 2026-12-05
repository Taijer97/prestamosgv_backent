"""Prueba de carga: N peticiones simultáneas contra la API.

Uso: python scripts/prueba_carga.py http://127.0.0.1:8002 DNI PIN
Lanza rondas de 50, 100 y 500 lecturas a la vez, 100 por endpoint y 50/100 logins. Use una copia de la base,
nunca la de producción: los logins quedan en la bitácora.
"""
import asyncio
import statistics
import sys
import time

import httpx

URL, DNI, PIN = sys.argv[1], sys.argv[2], sys.argv[3]
RUTAS = [
    "/api/health",
    "/api/v1/auth/me",
    "/api/v1/dashboard/resumen",
    "/api/v1/empenos",
    "/api/v1/clientes",
]


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))]


async def ronda(cliente, n, hacer):
    barrera = asyncio.Event()
    lat, codigos = [], {}

    async def una(i):
        await barrera.wait()
        t = time.perf_counter()
        try:
            r = await hacer(i)
            c = r.status_code
        except Exception as ex:  # timeouts, conexiones rechazadas
            c = type(ex).__name__
        lat.append((time.perf_counter() - t) * 1000)
        codigos[c] = codigos.get(c, 0) + 1

    tareas = [asyncio.create_task(una(i)) for i in range(n)]
    await asyncio.sleep(0.2)
    t0 = time.perf_counter()
    barrera.set()
    await asyncio.gather(*tareas)
    total = time.perf_counter() - t0
    ok = sum(v for k, v in codigos.items() if k == 200)
    return {
        "n": n, "total_s": round(total, 2), "rps": round(n / total, 1), "ok": ok,
        "codigos": codigos, "p50": round(pct(lat, 50)), "p95": round(pct(lat, 95)),
        "max": round(max(lat)), "media": round(statistics.mean(lat)),
    }


async def main():
    limites = httpx.Limits(max_connections=1000, max_keepalive_connections=0)
    async with httpx.AsyncClient(base_url=URL, timeout=60, limits=limites) as c:
        r = await c.post("/api/v1/auth/login", json={"dni": DNI, "pin": PIN})
        r.raise_for_status()
        h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        await c.get("/api/v1/dashboard/resumen", headers=h)  # calentar

        print("== Lecturas mixtas (health, me, dashboard, empeños, clientes) ==")
        for n in (50, 100, 500):
            res = await ronda(c, n, lambda i: c.get(RUTAS[i % len(RUTAS)], headers=h))
            print(res, flush=True)
            await asyncio.sleep(2)

        print("== Por endpoint, 100 simultáneas ==")
        for ruta in RUTAS:
            res = await ronda(c, 100, lambda i, ruta=ruta: c.get(ruta, headers=h))
            print(ruta, res, flush=True)
            await asyncio.sleep(1)

        print("== Login (bcrypt) simultáneo ==")
        for n in (50, 100):
            res = await ronda(c, n, lambda i: c.post("/api/v1/auth/login", json={"dni": DNI, "pin": PIN}))
            print(res, flush=True)
            await asyncio.sleep(2)


asyncio.run(main())
