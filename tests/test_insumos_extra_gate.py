"""Gate de archivos 'extra': bloquea/desbloquea la ejecución y muestra hint.

Regresiones que cubre:
- Un insumo sin slot válido (tipo_key == 'extra') bloquea Ejecutar aunque el
  resto de insumos esté completo.
- Al quitar el extra, el gate se desbloquea.
- El hint de ejecución nombra el archivo extra.
- La fila del insumo muestra "→ {tipo_key}" y color warning cuando es extra.
- FPE: un requerimiento sin columna CODIGO_SKU avisa (snackbar) sin bloquear.
"""

from pathlib import Path

import flet as ft
from openpyxl import Workbook

from src.core.g360_theme import G360Theme
from src.ui.reconocimiento_view import ReconocimientoView


class _AppStub:
    def __init__(self):
        self.page = None
        self.snackbars = []
        self.G360_ACCENT = G360Theme.accent_color()
        self.G360_SUCCESS = G360Theme.ok_color()
        self.G360_WARNING = G360Theme.warning_color()
        self.G360_ERROR = G360Theme.error_color()
        self.G360_ACCENT_2 = G360Theme.accent_2_color()

    def show_snackbar(self, msg, *args, **kwargs):
        self.snackbars.append(str(msg))

    def show_loading(self, *args, **kwargs):
        pass

    def hide_loading(self, *args, **kwargs):
        pass

    def _pick_files(self, *args, **kwargs):
        return []

    def _get_desktop_path(self):
        return Path.cwd()


class _PageStub:
    def __init__(self):
        self.actualizaciones = 0

    def update(self):
        self.actualizaciones += 1


def _view(tipo: str) -> ReconocimientoView:
    view = ReconocimientoView(_AppStub())
    view.build()
    view.tipo_actual = tipo
    return view


def _view_con_page(tipo: str):
    view = _view(tipo)
    page = _PageStub()
    view.app.page = page
    return view, page


def _extra_entry(nombre="otro.xlsx"):
    return {
        "ruta": nombre,
        "tipo": "Adjunto",
        "tipo_key": "extra",
        "lbl": nombre,
        "preview": None,
        "preview_loading": True,
    }


class TestExtraGate:
    def test_extra_bloquea_ejecucion(self):
        view, _page = _view_con_page("DC")
        view.df_historial = object()
        view.lista_path = "lista.xlsx"
        view._insumo_files.append(_extra_entry())
        view._verificar_puede_ejecutar()
        assert view.btn_ejecutar.disabled is True

    def test_extra_desbloquea_al_quitarlo(self):
        view, _page = _view_con_page("DC")
        view.df_historial = object()
        view.lista_path = "lista.xlsx"
        view._insumo_files.append(_extra_entry())
        view._verificar_puede_ejecutar()
        assert view.btn_ejecutar.disabled is True
        view._insumo_files = []
        view._verificar_puede_ejecutar()
        assert view.btn_ejecutar.disabled is False

    def test_hint_muestra_nombre_del_extra(self):
        view, _page = _view_con_page("DC")
        view.df_historial = object()
        view.lista_path = "lista.xlsx"
        view._insumo_files.append(_extra_entry("archivo_raro.xlsx"))
        view._verificar_puede_ejecutar()
        assert "archivo_raro.xlsx" in view.lbl_ejecutar_hint.value
        assert "sin insumo válido" in view.lbl_ejecutar_hint.value

    def test_fila_extra_muestra_tipo_con_arrow_y_warning(self):
        view = _view("DC")
        view._insumo_files.append(_extra_entry("archivo_raro.xlsx"))
        view._renderizar_lista_insumos()
        filas = view.insumo_list.controls
        encontrado = None
        color = None
        for c in filas:
            if isinstance(c, ft.Container):
                columna = c.content.controls[1]
                for ctrl in columna.controls:
                    if (
                        isinstance(ctrl, ft.Text)
                        and isinstance(ctrl.value, str)
                        and ctrl.value.startswith("→")
                    ):
                        encontrado = ctrl.value
                        color = ctrl.color
        assert encontrado == "→ extra"
        assert color == G360Theme.warning_color()

    def test_fpe_sin_codigo_sku_avisa_sin_bloquear(self, tmp_path):
        view = _view("FPE")
        xlsx = tmp_path / "req.xlsx"
        wb = Workbook()
        ws = wb.active
        ws.append(["ITEM", "CANTIDAD"])  # sin CODIGO_SKU
        wb.save(str(xlsx))
        view.app.page = None  # evitar update sin página montada
        view.df_historial = object()
        view._agregar_insumo(str(xlsx))
        # Se avisó por snackbar (no bloquea)
        assert len(view.app.snackbars) >= 1
        assert any("CODIGO_SKU" in s for s in view.app.snackbars)
        # El requerimiento quedó registrado (el cálculo no queda sin insumo)
        assert len(view.requerimientos_paths) == 1
