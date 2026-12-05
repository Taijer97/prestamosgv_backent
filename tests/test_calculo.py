from datetime import date
from decimal import Decimal

from app.services.calculo import Condiciones, liquidar, monto_maximo


def cond(**kw):
    base = dict(
        capital=Decimal("1000"),
        tasa_interes_mensual=Decimal("10"),
        tasa_mora_diaria=Decimal("0.5"),
        dias_minimos_cobro=15,
        dias_gracia=15,
        fecha_inicio=date(2026, 1, 1),
        fecha_vencimiento=date(2026, 1, 31),
    )
    base.update(kw)
    return Condiciones(**base)


def test_interes_minimo():
    liq = liquidar(cond(), date(2026, 1, 3))  # 2 días -> se cobran 15
    assert liq.dias_cobrados == 15
    assert liq.interes == Decimal("50.00")
    assert liq.mora == 0
    assert liq.estado == "VIGENTE"
    assert liq.total_desempeno == Decimal("1050.00")


def test_interes_por_dias():
    liq = liquidar(cond(), date(2026, 1, 21))  # 20 días
    assert liq.interes == Decimal("66.67")


def test_mora_y_gracia():
    liq = liquidar(cond(), date(2026, 2, 5))  # 35 días, 5 de atraso
    assert liq.dias_atraso == 5
    assert liq.mora == Decimal("25.00")
    assert liq.interes == Decimal("116.67")
    assert liq.estado == "VENCIDO"
    assert liq.fecha_limite_gracia == date(2026, 2, 15)
    assert liquidar(cond(), date(2026, 2, 16)).estado == "REMATE"


def test_monto_maximo():
    assert monto_maximo([(Decimal("1000"), Decimal("50")), (Decimal("300"), Decimal("40"))]) == Decimal("620.00")
