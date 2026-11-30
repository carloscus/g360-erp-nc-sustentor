"""Tests del módulo de redondeo ROUND_HALF_UP (away from zero).

Cubre:
- Empates de medio centavo (away from zero): 0.005→0.01, 2.5→3, -0.005→-0.01.
- Representación binaria de float: 2.675→2.68 (vía Decimal(str(x))).
- Bordes: None→None, NaN→NaN, inf→inf, ""→None.
- Paridad entre escalar y serie (Series/ndarray/list).
- Idempotencia: redondear(redondear(x)) == redondear(x).
"""

import math
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from src.core.redondeo import (
    REDONDEAR_PRECIO,
    REDONDEAR_PORCENTAJE,
    REDONDEAR_SOLES,
    redondear,
    redondear_serie,
)


# ── Empates: away from zero (no banker's rounding) ─────────────────────

@pytest.mark.parametrize(
    "entrada, n, esperado",
    [
        (0.005, 2, 0.01),  # empate hacia arriba
        (-0.005, 2, -0.01),  # empate hacia abajo (alejado de cero)
        (2.5, 0, 3.0),  # entero impar: away from zero
        (3.5, 0, 4.0),  # entero par: sigue away from zero (no banker's)
        (-2.5, 0, -3.0),
        (0.004, 2, 0.0),  # no es empate, hacia cero
        (-0.004, 2, -0.0),  # hacia cero
    ],
)
def test_empates_away_from_zero(entrada, n, esperado):
    assert redondear(entrada, n) == pytest.approx(esperado)


def test_2_675_via_str():
    """2.675 no es exactamente representable en float binario; vía str da 2.68."""
    assert redondear(2.675, 2) == pytest.approx(2.68)


# ── Bordes ──────────────────────────────────────────────────────────────

def test_none_devuelve_none():
    assert redondear(None, 2) is None
    assert redondear("", 2) is None


def test_nan_devuelve_nan():
    assert math.isnan(redondear(float("nan"), 2))


def test_inf_devuelve_inf():
    assert redondear(float("inf"), 2) == float("inf")
    assert redondear(float("-inf"), 2) == float("-inf")


def test_enteros_y_strings():
    assert redondear(5, 2) == 5.0
    assert redondear("12.345", 2) == pytest.approx(12.35)
    assert redondear("12.344", 2) == pytest.approx(12.34)


# ── Escalas constantes ──────────────────────────────────────────────────

def test_constantes_escalas():
    assert REDONDEAR_SOLES == 2
    assert REDONDEAR_PRECIO == 5
    assert REDONDEAR_PORCENTAJE == 4
    assert redondear(1.23456, REDONDEAR_PRECIO) == pytest.approx(1.23456)
    assert redondear(1.23456, REDONDEAR_SOLES) == pytest.approx(1.23)
    assert redondear(0.0549, REDONDEAR_PORCENTAJE) == pytest.approx(0.0549)


# ── Paridad escalar / serie ─────────────────────────────────────────────

@pytest.mark.parametrize(
    "valor",
    [0.005, -0.005, 2.675, 123.45678, 0.0, -7.25, float("nan"), float("inf")],
)
def test_paridad_escalar_serie(valor):
    n = 2
    escalar = redondear(valor, n)

    # lista
    lista = redondear_serie([valor], n)
    assert isinstance(lista, list)
    if math.isnan(escalar):
        assert math.isnan(lista[0])
    else:
        assert lista[0] == pytest.approx(escalar)

    # ndarray
    arr = redondear_serie(np.array([valor]), n)
    assert isinstance(arr, np.ndarray)
    if math.isnan(escalar):
        assert math.isnan(arr[0])
    else:
        assert arr[0] == pytest.approx(escalar)

    # Series
    ser = redondear_serie(pd.Series([valor]), n)
    assert isinstance(ser, pd.Series)
    if math.isnan(escalar):
        assert math.isnan(ser.iloc[0])
    else:
        assert ser.iloc[0] == pytest.approx(escalar)


def test_paridad_serie_multiples():
    valores = [0.005, -0.005, 2.675, 1.23456, -3.5]
    esperados = [redondear(v, 2) for v in valores]
    serie = redondear_serie(pd.Series(valores), 2)
    for v, e in zip(serie, esperados):
        if math.isnan(e):
            assert math.isnan(v)
        else:
            assert v == pytest.approx(e)


# ── Idempotencia ────────────────────────────────────────────────────────

@pytest.mark.parametrize("valor", [0.005, 2.675, -3.555, 123.456789, -0.004])
def test_idempotencia(valor):
    una = redondear(valor, 2)
    dos = redondear(una, 2)
    assert dos == pytest.approx(una)


def test_idempotencia_serie():
    valores = pd.Series([0.005, -0.005, 2.675, -3.555])
    una = redondear_serie(valores, 2)
    dos = redondear_serie(una, 2)
    for a, b in zip(una, dos):
        if math.isnan(a):
            assert math.isnan(b)
        else:
            assert b == pytest.approx(a)


def test_decimal_entrada_sin_ruido_binario():
    """Decimal(str) se usa directo: no pasa por float."""
    assert redondear(Decimal("2.675"), 2) == pytest.approx(2.68)
    assert redondear(Decimal("0.005"), 2) == pytest.approx(0.01)
    assert redondear(Decimal("-0.005"), 2) == pytest.approx(-0.01)
    assert redondear(Decimal("2.5"), 0) == pytest.approx(3.0)


def test_string_decimal_sin_float_intermedio():
    """Strings se parsean como Decimal directo, no como float."""
    assert redondear("2.675", 2) == pytest.approx(2.68)
    assert redondear("0.005", 2) == pytest.approx(0.01)
    assert redondear("  2.675  ", 2) == pytest.approx(2.68)  # con espacios
    assert math.isnan(redondear("nan", 2))


def test_inf_explícitos():
    """Inf y -inf se preservan como tales, por float y por string."""
    assert redondear(float("inf"), 2) == float("inf")
    assert redondear(float("-inf"), 2) == float("-inf")
    assert redondear("inf", 2) == float("inf")
    assert redondear("-inf", 2) == float("-inf")


def test_paridad_decimal_en_serie():
    """Decimal en serie redondea igual que su escalar (paridad exacta)."""
    valores = [Decimal("2.675"), Decimal("-0.005"), Decimal("3.5"), Decimal("0.0049")]
    esperados = [redondear(v, 2) for v in valores]
    serie = redondear_serie(pd.Series(valores), 2)
    for v, e in zip(serie, esperados):
        assert v == pytest.approx(e)


def test_paridad_string_en_serie():
    """Strings en serie redondean igual que su escalar."""
    valores = ["2.675", "-0.005", "3.5", "0.0049", "", "nan"]
    esperados = [redondear(v, 2) for v in valores]
    # "" y "nan" -> None en redondear -> nan en serie.
    esperados_serie = [float("nan") if e is None else e for e in esperados]
    serie = redondear_serie(pd.Series(valores, dtype=object), 2)
    for v, e in zip(serie, esperados_serie):
        if math.isnan(e):
            assert math.isnan(v)
        else:
            assert v == pytest.approx(e)
