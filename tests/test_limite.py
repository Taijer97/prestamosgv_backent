"""Límite de peticiones simultáneas: las de más esperan turno y, si la espera se alarga, reciben 503."""

import asyncio

from app.core.limite import LimiteConcurrencia


def _app_lenta(atendiendo: list[int], pico: list[int]):
    async def app(scope, receive, send):
        atendiendo[0] += 1
        pico[0] = max(pico[0], atendiendo[0])
        await asyncio.sleep(0.05)
        atendiendo[0] -= 1
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})
    return app


async def _pedir(app, path="/api/v1/x") -> int:
    estado = {}

    async def send(msg):
        if msg["type"] == "http.response.start":
            estado["status"] = msg["status"]

    await app({"type": "http", "path": path}, None, send)
    return estado["status"]


def test_limita_las_peticiones_atendidas_a_la_vez():
    atendiendo, pico = [0], [0]
    app = LimiteConcurrencia(_app_lenta(atendiendo, pico), maximo=3, espera_maxima=5)

    async def correr():
        return await asyncio.gather(*[_pedir(app) for _ in range(20)])

    assert asyncio.run(correr()) == [200] * 20  # todas se atienden, en tandas de 3
    assert pico[0] == 3


def test_responde_503_si_la_espera_supera_el_maximo_y_no_limita_lo_excluido():
    atendiendo, pico = [0], [0]
    app = LimiteConcurrencia(_app_lenta(atendiendo, pico), maximo=1, espera_maxima=0.01, excluir=("/api/health",))

    async def correr():
        return await asyncio.gather(_pedir(app), _pedir(app), *[_pedir(app, "/api/health") for _ in range(3)])

    primera, segunda, *salud = asyncio.run(correr())
    assert (primera, segunda) == (200, 503)
    assert salud == [200, 200, 200]
