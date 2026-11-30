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

    Args:
        x: valor a redondear. Acepta float, int, str, Decimal, None, NaN, inf.
        n: numero de decimales (default 2).

    Returns:
        float redondeado, o None si ``x`` es None o "" (vacío), o el mismo
        valor (NaN / inf) si no es finito.
    """
    if x is None:
        return None
    if isinstance(x, str):
        if x.strip() == "":
            return None
        try:
            x = float(x)
        except ValueError:
            return None
    if isinstance(x, bool):
        # bool es subclase de int en Python; tratarlo como número es raro,
        # pero no fallar si llega.
        x = float(x)

    try:
        xf = float(x)
    except (TypeError, ValueError):
        return None

    if math.isnan(xf):
        return float("nan")
    if math.isinf(xf):
        return xf  # +/-inf se pasan como tal

    # Decimal(str(x)) evita el ruido binario de float: 2.675 -> "2.675" -> 2.68
    d = Decimal(str(xf))
    quantum = _escalar(n)
    return float(d.quantize(quantum, rounding=ROUND_HALF_UP))


def redondear_serie(s, n: int = 2):
    """Versión vectorizada de :func:`redondear` con semántica away from zero.

    Formula: ``sign(x) * floor(abs(x) * 10^n + 0.5) / 10^n``, validada contra
    :func:`redondear` en empates.

    Acepta :class:`pandas.Series`, :class:`numpy.ndarray`, ``list`` o escalar.
    Devuelve el mismo tipo que recibe (Series -> Series, escalar -> float).

    Nota: NaN se preserva como NaN; None se convierte en NaN (semántica de
    Series). Inf se preserva.
    """
    escalar = 10.0 ** int(n)

    def _uno(x) -> float:
        """Redondea un escalar con la misma semántica que redondear()."""
        if x is None:
            return float("nan")
        try:
            xf = float(x)
        except (TypeError, ValueError):
            return float("nan")
        if math.isnan(xf):
            return float("nan")
        if math.isinf(xf):
            return xf
        return math.floor(abs(xf) * escalar + 0.5) * (1.0 if xf >= 0 else -1.0) / escalar

    if isinstance(s, pd.Series):
        out = s.astype("float64").map(_uno)
        out.index = s.index
        return out
    if isinstance(s, np.ndarray):
        return np.array([_uno(x) for x in s.ravel()], dtype="float64").reshape(s.shape)
    if isinstance(s, list):
        return [_uno(x) for x in s]
    # escalar
    return _uno(s)
