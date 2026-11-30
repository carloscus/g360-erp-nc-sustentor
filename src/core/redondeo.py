"""Redondeo de cálculos finales con semántica ROUND_HALF_UP (away from zero).

Un solo módulo centraliza el redondeo de la app para que todos los puntos
finales (estrategias, expediente, render Excel/DOCX/QR/auditoría, resultados_view,
domain, pre-motor normalization+utils, reportes compras) usen la misma regla:

- Empates de medio centavo se redondean **lejos de cero**: 0.005 -> 0.01,
  2.5 -> 3, -0.005 -> -0.01. Nunca "redondeo al par" (banker's) de Python.
- Decimales se leen desde Decimal(str(x)) para floats, para que 2.675 ->
  2.68 (no 2.67 por representación binaria de float).
- None -> None, NaN -> NaN, inf -> inf, "" -> None.
- Devuelve float.

Constantes de escala:
    REDONDEAR_SOLES = 2      montos y totales
    REDONDEAR_PRECIO = 5     precios unitarios (acuerdo comercial)
    REDONDEAR_PORCENTAJE = 4 % y fracciones de descuento
"""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
import math
from typing import Union

import numpy as np
import pandas as pd

# ── Escalas de decimales por tipo de dato ──────────────────────────────
REDONDEAR_SOLES = 2
REDONDEAR_PRECIO = 5
REDONDEAR_PORCENTAJE = 4

_SCALA = {
    REDONDEAR_SOLES: Decimal("0.01"),
    REDONDEAR_PRECIO: Decimal("0.00001"),
    REDONDEAR_PORCENTAJE: Decimal("0.0001"),
}


def _escalar(n: int) -> Decimal:
    """Devuelve 10^-n como Decimal (el quantum para quantize)."""
    try:
        return _SCALA[n]
    except KeyError:
        return Decimal(1).scaleb(-n)  # 10^-n


def redondear(x, n: int = 2) -> float | None:
    """Redondea ``x`` a ``n`` decimales con ROUND_HALF_UP (away from zero).

    Ramifica por tipo de entrada para evitar ruido de punto flotante:

    - ``Decimal``: se usa ``str(x)`` directo (no pasa por float).
    - ``str``: se usa ``Decimal(x.strip())`` sin conversión a float intermedio.
    - Numéricos no-Decimal (int, float): se convierten con ``float(x)``.

    Args:
        x: valor a redondear. Acepta float, int, str, Decimal, None, NaN, inf.
        n: numero de decimales (default 2).

    Returns:
        float redondeado, o None si ``x`` es None o "" (vacío), o el mismo
        valor (NaN / inf) si no es finito.
    """
    if x is None:
        return None
    if isinstance(x, bool):
        # bool es subclase de int en Python; tratarlo como número es raro,
        # pero no fallar si llega.
        x = float(x)

    if isinstance(x, Decimal):
        d = x
    elif isinstance(x, str):
        s = x.strip()
        if s == "":
            return None
        try:
            d = Decimal(s)
        except InvalidOperation:
            return None
    else:
        try:
            xf = float(x)
        except (TypeError, ValueError):
            return None
        if math.isnan(xf):
            return float("nan")
        if math.isinf(xf):
            return xf
        d = Decimal(str(xf))

    # Protección contra quantum inválido o desbordamiento en el contexto
    # decimal. Si quantize falla, caemos al redondeo manual away from zero
    # como última defensa (misma semántica: floor(|x| * 10^n + 0.5) * 10^-n).
    quantum = _escalar(n)
    try:
        return float(d.quantize(quantum, rounding=ROUND_HALF_UP))
    except (InvalidOperation, OverflowError):
        try:
            xf = float(d)
        except (TypeError, ValueError):
            return None
        if math.isnan(xf) or math.isinf(xf):
            return xf
        escala = float(quantum)  # 10^-n
        return (
            math.floor(abs(xf) / escala + 0.5) * (1.0 if xf >= 0 else -1.0) * escala
        )


def redondear_serie(s, n: int = 2):
    """Versión vectorizada de :func:`redondear` con semántica away from zero.

    Cada elemento se redondea delegando en :func:`redondear`, lo que garantiza
    paridad exacta escalar/serie (mismo camino Decimal(str) para floats y
    mismos bordes None/NaN/inf). Rendimiento: map/list comprehension sobre los
    elementos; suficiente para los volúmenes de cálculo de la app.

    Acepta :class:`pandas.Series`, :class:`numpy.ndarray`, ``list`` o escalar.
    Devuelve el mismo tipo que recibe (Series -> Series, escalar -> float).

    Nota: NaN se preserva como NaN; None y cadena vacía se convierten en NaN
    (semántica de Series). Inf se preserva.
    """

    def _uno(x) -> float:
        """Redondea un escalar delegando en redondear() para paridad exacta."""
        if x is None:
            return float("nan")
        resultado = redondear(x, n)
        if resultado is None:  # cubre "" y strings no interpretables
            return float("nan")
        return resultado

    if isinstance(s, pd.Series):
        out = s.map(_uno)
        out.index = s.index
        return out
    if isinstance(s, np.ndarray):
        return np.array([_uno(x) for x in s.ravel()], dtype="float64").reshape(s.shape)
    if isinstance(s, list):
        return [_uno(x) for x in s]
    # escalar
    return _uno(s)
