# Iconos exactos (Fase 3): se usan los tokens de G360Theme cuando hay valor exacto.
# Excepciones que quedan como literales por no tener token exacto: 13, 15, 17, 19, 20, 22, 40.
# Tokens disponibles: ICON_INLINE=14, ICON_ACTION=16, ICON_FEATURE=18, ICON_HERO=20, ICON_EMPTY=32, ICON_EMPTY_LG=48.
# -*- coding: utf-8 -*-
import flet as ft
import pandas as pd
import logging
import threading
from datetime import datetime, timedelta
from pathlib import Path

# Excepciones de tokenización de padding (valores sin token exacto en G360Theme).
# Solo se tokenizan valores con token exacto: 4 (SPACE_XS), 8 (SPACE_SM),
# 12 (SPACE_MD), 16 (SPACE_LG), 24 (SPACE_XL).
# Los siguientes literales se dejan sin tokenizar y documentan aquí por trazabilidad:
#   - vertical=6 en ft.Padding.symmetric(horizontal=16, vertical=6)  (línea ~732)
#   - vertical=10 en ft.Padding.symmetric(horizontal=12, vertical=10)  (líneas ~2963, 3024, 3287)
#   - vertical=4 en ft.Padding.symmetric(horizontal=8, vertical=4)  (línea ~4054) — 4 tiene token SPACE_XS pero se deja vertical literal por consistencia con la excepción del grupo
#   - vertical=2 en ft.Padding.symmetric(horizontal=8, vertical=2)  (línea ~4441)
#   - top=2 en ft.Padding.only(left=8, right=8, top=2, bottom=8)  (línea ~4540)
#   - vertical=10 en ft.Padding.symmetric(horizontal=24, vertical=10)  (línea ~5723)
# Nota: en la línea ~4054 se tokeniza horizontal=8→SPACE_SM; vertical=4 queda literal por decisión de excepciones del grupo.

_logger = logging.getLogger("g360.app")


def _safe_update(page):
    """page.update() seguro para background threads."""
    try:
        page.update()
    except Exception as ex:
        import logging

        logging.getLogger("g360").exception("page.update() fallo: %s", ex)


def _cartucho_previas(carpeta_export) -> list:
    """Cartuchos .zip ya generados en la carpeta de export (mas nuevo primero)."""
    try:
        return sorted(
            (p for p in Path(carpeta_export).glob("cartucho-*.zip") if p.is_file()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
    except OSError:
        return []


def _msgs_cartucho(carpeta_export, r=None, ex=None) -> tuple[str, str]:
    """Mensajes de estado del export de cartucho.

    Devuelve (texto_status, texto_snackbar) para los tres momentos del flujo:
    creando (r/ex=None), creado (r=dict) y error (ex=Exception). Vive fuera
    del handler anidado para poder testear los textos sin montar la card.
    """
    carpeta = str(carpeta_export)
    if ex is not None:
        if isinstance(ex, FileExistsError):
            return (
                f"✗ Ya existe un cartucho con ese nombre: {ex}\n"
                f"Espera un momento y vuelve a exportar.",
                "✗ Ya existe un cartucho con ese nombre. Reintenta.",
            )
        return (f"✗ No se pudo crear el cartucho: {ex}", f"✗ No se pudo crear el cartucho: {ex}")
    if r is not None:
        filas = r.get("ventas_filas", 0)
        mb = r.get("zip_mb", 0)
        # Frescura de la copia recién creada (dd/mm/yyyy HH:MM + edad).
        # Los `exportar` inyectados en tests no la traen: se omite en ese
        # caso en vez de mostrar un "?" al usuario.
        _frescura = ""
        try:
            from src.core.cartucho import frescura_cartucho
            from src.core.fechas import fecha_hora_ui

            _gen = r.get("generado_en")
            if _gen:
                _frescura = f"\nGenerado {fecha_hora_ui(_gen, _gen)} ({frescura_cartucho(_gen)})"
                if r.get("generado_por"):
                    _frescura += f" por {r['generado_por']}"
                _frescura += "."
        except Exception:
            _frescura = ""
        # Un incremental DICE que lo es. Si el mensaje es igual que el del
        # completo, el usuario cree que mando el historico entero y el
        # cliente recibe una ventana y se queda sin el resto sin enterarse.
        if r.get("incremental"):
            rango = r.get("rango") or {}
            desde = rango.get("desde", "?")
            hasta = rango.get("hasta", "?")
            return (
                f"V Cartucho incremental creado\n{r.get('zip')}\n"
                f"{filas:,} filas · {mb} MB · desde {desde} hasta {hasta}. "
                f"Se SUMA a lo que ya tenga el cliente; no lo reemplaza.{_frescura}",
                f"V Cartucho incremental ({filas:,} filas, {mb} MB, desde {desde}). "
                f"Est� en {carpeta}",
            )
        return (
            f"V Cartucho creado\n{r.get('zip')}\n"
            f"{filas:,} filas · {mb} MB. "
            f"Copialo a la otra PC (Importar cartucho).{_frescura}",
            f"V Cartucho creado ({filas:,} filas, {mb} MB). Est� en {carpeta}",
        )
    previas = _cartucho_previas(carpeta_export)
    if previas:
        mb = sum(p.stat().st_size for p in previas) / 1024 / 1024
        info = f"Hay {len(previas)} cartucho(s) anterior(es) ({mb:,.0f} MB) en la misma carpeta."
    else:
        info = "Es el primero en esa carpeta."
    return (
        f"⏳ Creando cartucho…\nCarpeta: {carpeta}\n"
        f"Verifica el contrato de forma, hace checkpoint y comprime "
        f"(puede tardar varios minutos).",
        f"⏳ Creando cartucho… {info}",
    )


def validar_fecha_desde(d: str) -> str | None:
    """Valida el 'desde' libre del cartucho incremental.

    El campo acepta cualquier fecha (ej. 2026-08-01) y carga hasta hoy.
    Devuelve el mensaje de error si es invalida, None si esta bien. Se valida
    con el dialogo abierto para no arrancar un export que va a fallar igual
    minutos despues.
    """
    import re as _re
    from datetime import date as _date

    d = (d or "").strip()
    if not d:
        return "Pon la fecha 'desde' o elegi cartucho completo"
    if not _re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
        return f"Fecha invalida {d!r}: usa AAAA-MM-DD (ej. 2026-08-01)"
    try:
        _date(int(d[:4]), int(d[5:7]), int(d[8:10]))
    except ValueError:
        return f"Fecha inexistente {d!r}: revisa dia y mes"
    return None


def _correr_export_cartucho(
    carpeta_export, status, btn_export, app, page, exportar, desde=None, hasta=None
) -> threading.Thread:
    """Exporta el cartucho en background avisando cada etapa.

    Deshabilita el boton mientras corre (el doble click crearia dos cartuchos
    y el segundo fallaria por nombre duplicado) y lo rehabilita SIEMPRE, en un
    finally: si solo se hiciera en el camino feliz, un error dejaria el boton
    muerto y habria que recargar la app para reintentar.

    `desde`/`hasta` acotan el cartucho a un rango (incremental). Sin ellos es
    completo, que es lo que necesita una PC que arranca de cero.

    `exportar` se inyecta para poder testear el flujo sin comprimir 3 GB.
    Devuelve el Thread (los tests hacen join).
    """
    btn_export.disabled = True
    status.value, aviso = _msgs_cartucho(carpeta_export)
    # ETA estimada al arrancar, por tamano de la DB. Es aproximada (el disco
    # y la CPU la mueven), pero "unos 5 min" prepara mejor que "puede tardar".
    try:
        from src.core import ventas_db as _vdb
        from src.core.cartucho import _estimar_export_segundos, _fmt_dur

        _mb = _vdb.db_path().stat().st_size if _vdb.db_exists() else 0
        _eta = _estimar_export_segundos(_mb)
        if _eta > 0:
            status.value = f"{status.value}\nTiempo estimado: ~{_fmt_dur(_eta)}"
    except Exception:
        pass
    status.color = app.G360_ACCENT
    app.show_snackbar(aviso, app.G360_ACCENT)
    _safe_update(page)

    def run():
        def _prog(etapa: str, msg: str):
            try:
                status.value = msg
                _safe_update(page)
            except Exception:
                pass

        try:
            # Solo se pasan kwargs cuando hay rango: el cartucho completo es
            # "sin argumentos" y los `exportar` inyectados en los tests no
            # aceptan kwargs. El progress_cb es opcional y los inyectados lo
            # ignoran si no lo aceptan.
            _kw = dict({"desde": desde, "hasta": hasta} if desde or hasta else {})
            try:
                r = exportar(**_kw, progress_cb=_prog)
            except TypeError:
                r = exportar(**_kw)
            texto, aviso = _msgs_cartucho(carpeta_export, r=r)
            try:
                _segs = (r or {}).get("segundos")
                if _segs:
                    from src.core.cartucho import _fmt_dur as _fd

                    texto = f"{texto}\nListo en {_fd(_segs)}."
            except Exception:
                pass
            status.value = texto
            status.color = app.G360_SUCCESS
            app.show_snackbar(aviso, app.G360_SUCCESS)
            # Aviso explícito para compartir: el usuario pidió el ZIP para
            # llevarlo a otra PC, así que hay que decirle dónde quedó y que
            # ya lo puede copiar. La cola del snackbar lo muestra despues del
            # aviso de exito, sin pisarlo (antes habia un sleep a mano).
            try:
                zip_path = (r or {}).get("zip")
                if zip_path:
                    app.show_snackbar(
                        f"Para compartir: copia {zip_path} a la otra PC",
                        app.G360_ACCENT,
                    )
            except Exception:
                pass
        except Exception as ex:  # noqa: BLE001 - se muestra al usuario
            texto, aviso = _msgs_cartucho(carpeta_export, ex=ex)
            status.value = texto
            status.color = app.G360_ERROR
            app.show_snackbar(aviso, app.G360_ERROR)
        finally:
            btn_export.disabled = False
        _safe_update(page)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


from src.core.g360_theme import G360Theme, safe_handler
from src.core.fechas import fecha_ui
from src.core.ventas_db_client import VentasDbClient
from src.core import ventas_db
from src.ui.catalog import (
    CATALOGO,
    DOC_HISTORICO,
    DOC_HISTORICO_LABEL,
    MODALIDAD_CONSOLIDADO,
    MODALIDAD_INDIVIDUAL,
    ORDEN_CASOS,
    HistorialConfig,
)
from src.ui.widgets import control_factory


"""Constructores de UI de ReconocimientoView (mixins).

Construcción de tarjetas, paneles, la tira de captura y la card de estado de
la DB. Heredado por ReconocimientoView (src/ui/reconocimiento_view.py)."""


class _ViewPanels:
    def _init_controls(self):
        # Card de Reportes de compras: estado propio, se construye UNA vez
        # y se reutiliza en cada rebuild del layout (cambiar de caso no la
        # toca; solo el reset general la limpia y colapsa).
        from src.ui.reporte_panel import ReportePanel

        self.reporte_panel = ReportePanel(self.app, self)

        self.tipo_dropdown = control_factory.dropdown(
            "Tipo de caso",
            expand=True,
            value=self.tipo_actual,
            on_select=self._on_tipo_change,
        )
        self._construir_tipo_selector()

        self.lbl_historial = ft.Text("Ninguno", size=12, color=G360Theme.text_muted_color())
        self.lbl_lista = ft.Text("Ninguno", size=12, color=G360Theme.text_muted_color())
        self.lbl_requerimientos_list = ft.Column([], spacing=G360Theme.SPACE_XS)
        self.lbl_requerimientos_count = ft.Text(
            "Ninguno", size=12, color=G360Theme.text_muted_color()
        )

        # Search state (inline)
        self._search_vend_id = None
        self._search_vend_nom = None
        self._search_cli_id = None
        self._search_fac_id = None
        self._sel_clientes: list[tuple] = []  # [(id_cliente, nombre)]
        self._sel_facturas: list[tuple] = []  # [(id_cliente, fac_id)]
        self._sel_pedidos: list[tuple] = []  # [(id_cliente, pedido_id)]
        self._sel_ordenes: list[tuple] = []  # [(id_cliente, oc_id)]
        self._busq_active_cid: str = ""  # cliente activo para pickers de docs
        self.busq_cli_selector: ft.Dropdown | None = None  # selector multi-cliente
        self._busq_df = None  # ultimo resultado de Buscar
        self._hist_fragmento: dict | None = None  # stats del fragmento aplicado
        self._cli = VentasDbClient()
        # Anclados (favoritos) por usuario: se ven primero en la cascada.
        _pin = ventas_db.load_pinned()
        self._pinned_clientes: list[str] = _pin["clientes"]
        self._pinned_vendedores: list[str] = _pin["vendedores"]
        # Recientes: ultimos clientes/vendedores usados en el picker.
        self._recent_clientes: list[str] = ventas_db.load_recent("clientes")
        self._recent_vendedores: list[str] = ventas_db.load_recent("vendedores")

        self.config_container = ft.Container(padding=10)

        self.modalidad_radio = ft.RadioGroup(
            content=ft.Row(
                [
                    ft.Radio(value=MODALIDAD_INDIVIDUAL, label="Individual — por factura"),
                    ft.Radio(value=MODALIDAD_CONSOLIDADO, label="Consolidado — varias facturas"),
                ],
                spacing=G360Theme.SPACE_MD,
            ),
            value=MODALIDAD_INDIVIDUAL,
            on_change=self._on_modalidad_change,
        )
        # Historico config checkboxes (ETapa B)
        self.historico_incluir_ctrls: dict[str, ft.Checkbox] = {}
        self.historico_calc_ctrls: dict[str, ft.Checkbox] = {}
        # Sin selectores legacy: la selección vive en el fragmento aplicado
        # (_sel_clientes/_sel_facturas vía pickers). Los ClienteFacturaSelector
        # (ci/pd/fp/sf/df/pb) nunca se montaron al layout y se eliminaron.
        # Se mantiene un stub de `factura_dropdown` para no romper _collect_ui_values.
        # width=0 es una excepción de layout documentada: el control nunca se monta
        # al layout (solo existe como atributo para handlers legacy), así que su ancho
        # no afecta la UI y no se cambia a WIDTH_FILTER.
        self.factura_dropdown = control_factory.dropdown("Seleccionar Factura", width=0)
        # Placeholders para atributos que handler antiguos aún referencian.
        for _suf in ("ci", "df", "fp", "sf", "pb", "pd"):
            setattr(self, f"selector_{_suf}", None)
            setattr(self, f"cliente_dropdown_{_suf}", None)
            if _suf in ("ci", "df"):
                setattr(self, f"factura_dropdown_{_suf}", None)
        self.alertas_nc_container_sf = ft.Container(visible=False)

        self.fecha_desde = control_factory.text_field(
            "Desde (dd-mm-aaaa)", width=control_factory.WIDTH_DATE
        )
        self.fecha_hasta = control_factory.text_field(
            "Hasta (dd-mm-aaaa)", width=control_factory.WIDTH_DATE
        )
        # Fila de período — se muestra solo sin fragmento (sin busqueda segmentada)
        self._periodo_row = ft.Row(
            [
                self.fecha_desde,
                ft.Icon(ft.Icons.ARROW_FORWARD, size=G360Theme.ICON_INLINE, color=G360Theme.text_muted_color()),
                self.fecha_hasta,
            ],
            spacing=10,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

        self.mecanica_dropdown = control_factory.dropdown(
            "Mecánica",
            width=control_factory.WIDTH_FILTER,
            value="12+1",
            on_select=self._on_mecanica_change,
        )
        self.mecanica_dropdown.options = [
            ft.dropdown.Option("12+1"),
            ft.dropdown.Option("24+2"),
            ft.dropdown.Option("48+1"),
            ft.dropdown.Option("personalizado", "Personalizado"),
        ]
        self.mecanica_personalizada = control_factory.text_field(
            "Mecánica (ej: 10+2)",
            width=control_factory.WIDTH_FILTER,
        )
        self.mecanica_personalizada.visible = False

        self.vendedor_dropdown = control_factory.dropdown(
            "Vendedor",
            icon=ft.Icons.PERSON_OUTLINED,
            width=control_factory.WIDTH_FILTER,
            search=True,
            hint="Todos los vendedores…",
            on_select=self._on_vendedor_change,
        )

        self.selector_pd = None  # placeholder eliminado (legacy)
        self.fecha_desde_pd = control_factory.text_field(
            "Desde (dd-mm-aaaa)", width=control_factory.WIDTH_DATE
        )
        self.fecha_hasta_pd = control_factory.text_field(
            "Hasta (dd-mm-aaaa)", width=control_factory.WIDTH_DATE
        )

        self.chk_ocultar_cero = control_factory.checkbox(
            "Ocultar diferencias 0.00",
            value=True,
            on_change=self._on_opciones_calculo_change,
        )
        self.chk_gen_nd = control_factory.checkbox(
            "Calcular Nota de Débito para diferencias negativas",
            on_change=self._on_opciones_calculo_change,
        )
        self.chk_solo_ndb = control_factory.checkbox(
            "Solo NDB (sin NC)",
            on_change=self._on_opciones_calculo_change,
        )

        # Textarea con altura definida (min_lines=3 ≈ 80px): antes sin min_lines
        # la altura la decidia el contenido y la caja final crecia sin regla.
        # Sin width fijo: se estira al ancho de su columna (Bloque B).
        # bgcolor/border de la factory: mismo tono hundido que los dropdowns.
        self.observaciones = ft.TextField(
            label="Observaciones (opcional)",
            border=ft.OutlineInputBorder(
                border_radius=control_factory.RADIUS,
                side=ft.BorderSide(1, G360Theme.border_subtle_color()),
            ),
            text_size=control_factory.TEXT_SIZE,
            multiline=True,
            min_lines=3,
            max_lines=5,
            dense=True,
            bgcolor=control_factory.COLOR_INPUT,
            content_padding=control_factory.CONTENT_PADDING,  # 12/8: coincide con la caja de los demas inputs
        )

        self.antecedentes = ft.TextField(
            label="Antecedentes / Análisis Comercial *",
            border_radius=control_factory.RADIUS,
            text_size=control_factory.TEXT_SIZE,
            multiline=True,
            min_lines=3,
            max_lines=6,
            hint_text="Ej: Acuerdo del 10/09/2025, precio aprobado S/ 2.90...",
            dense=True,
            bgcolor=control_factory.COLOR_INPUT,
            border=control_factory.BORDER_INPUT,
            content_padding=control_factory.CONTENT_PADDING,  # 12/8: coincide con la caja de los demas inputs
        )

        self.meta_monto = control_factory.text_field("Meta (S/)", width=control_factory.WIDTH_DATE)
        self.rebate_pct = ft.TextField(
            label="% Rebate",
            width=150,
            height=42,  # coincide con control_factory.HEIGHT (text_field)
            border=ft.OutlineInputBorder(
                border_radius=control_factory.RADIUS,
                side=ft.BorderSide(1, G360Theme.border_subtle_color()),
            ),
            text_size=control_factory.TEXT_SIZE,
            dense=True,
            bgcolor=control_factory.COLOR_INPUT,
            content_padding=control_factory.CONTENT_PADDING,  # 12/8: falta para que la caja mida igual que los demas inputs
        )

        # Gap unificado a SPACE_SM (8): antes un grupo iba en 4 y otro en 12.
        self.sort_mode_radio = ft.RadioGroup(
            content=ft.Column(
                [
                    ft.Radio(value="fecha_asc", label="FIFO (fecha ascendente)"),
                    ft.Radio(value="fecha_desc", label="LIFO (fecha descendente)"),
                    ft.Radio(value="cantidad_asc", label="Menor cantidad primero"),
                    ft.Radio(value="cantidad_desc", label="Mayor cantidad primero"),
                ],
                spacing=G360Theme.SPACE_SM,
            ),
            value="fecha_asc",
        )
        self.chk_forzar_cant = control_factory.checkbox("Forzar cantidad solicitada", value=True)

        self.sort_mode_dc_radio = ft.RadioGroup(
            content=ft.Row(
                [
                    ft.Radio(value="fecha_asc", label="FIFO (antiguas primero)"),
                    ft.Radio(value="fecha_desc", label="LIFO (nuevas primero)"),
                    ft.Radio(value="cantidad_desc", label="Mayor volumen primero"),
                    ft.Radio(value="cantidad_asc", label="Menor volumen primero"),
                    ft.Radio(value="dif_desc", label="Mayor diferencia primero"),
                ],
                spacing=G360Theme.SPACE_SM,
                scroll=ft.ScrollMode.AUTO,
            ),
            value="fecha_desc",
        )

        import datetime as _dt

        default_min = _dt.datetime(2020, 1, 1)
        default_max = _dt.datetime(2030, 12, 31)

        self.selector_fp = None  # placeholder eliminado (legacy)
        self.fp_desde = ft.DatePicker(
            on_change=self._on_fp_desde_change,
            first_date=default_min,
            last_date=default_max,
        )
        self.fp_hasta = ft.DatePicker(
            on_change=self._on_fp_hasta_change,
            first_date=default_min,
            last_date=default_max,
        )
        self.fecha_desde_fp = ft.OutlinedButton(
            content=ft.Row(
                [ft.Icon(ft.Icons.CALENDAR_MONTH), ft.Text("Desde: Sin filtro")], spacing=G360Theme.SPACE_XS
            ),
            on_click=self._abrir_fp_desde,
            style=ft.ButtonStyle(padding=ft.Padding.symmetric(horizontal=14)),
        )
        self.fecha_hasta_fp = ft.OutlinedButton(
            content=ft.Row(
                [ft.Icon(ft.Icons.CALENDAR_MONTH), ft.Text("Hasta: Sin filtro")], spacing=G360Theme.SPACE_XS
            ),
            on_click=self._abrir_fp_hasta,
            style=ft.ButtonStyle(padding=ft.Padding.symmetric(horizontal=14)),
        )

        self.selector_sf = None  # placeholder eliminado (legacy)
        self.alertas_nc_container_sf = ft.Container(
            visible=False,
            padding=G360Theme.SPACE_MD,
            border_radius=G360Theme.RADIUS_CONTROL,
            bgcolor=G360Theme.surface_variant_color(),
            border=ft.Border.all(1, G360Theme.border_subtle_color()),
        )

        self.selector_df = None  # placeholder eliminado (legacy)
        self.descuento_pct = control_factory.text_field(
            "% Descuento",
            width=control_factory.WIDTH_FIELD,
            keyboard=ft.KeyboardType.NUMBER,
            on_change=self._on_descuento_pct_change,
        )
        self.motivo_descuento = control_factory.text_field(
            "Motivo del descuento (opcional)",
            width=control_factory.WIDTH_FILTER,
            tooltip="Ejemplos: rebate · omisión · adicional promocional · feria · acuerdo comercial",
        )
        self.selector_pb = None  # placeholder eliminado (legacy)

        self.linea_checkboxes: dict[str, ft.Checkbox] = {}
        self.linea_checkbox_container = ft.Container(
            content=ft.Column([], spacing=G360Theme.SPACE_XS, scroll=ft.ScrollMode.AUTO),
            height=180,
            border=G360Theme.hr().color,
            border_radius=G360Theme.RADIUS_CONTROL,
            padding=10,
        )
        self.linea_select_all_btn = ft.FilledButton(
            ft.Text("Seleccionar todas"),
            on_click=self._linea_select_all,
            height=G360Theme.BTN_HEIGHT_XS,
            style=ft.ButtonStyle(padding=ft.Padding.symmetric(horizontal=10)),
        )
        self.linea_clear_btn = ft.FilledButton(
            ft.Text("Limpiar"),
            on_click=self._linea_clear,
            height=G360Theme.BTN_HEIGHT_XS,
            style=ft.ButtonStyle(padding=ft.Padding.symmetric(horizontal=10)),
        )
        self.categoria_nc_checkboxes: dict[str, ft.Checkbox] = {}
        for cat_key, cat_label in [
            ("devolucion", "Devoluciones (NCR)"),
            ("descuento", "Descuentos (NC)"),
            ("cargo", "Cargos (NDB/ND)"),
        ]:
            self.categoria_nc_checkboxes[cat_key] = control_factory.checkbox(
                cat_label,
                value=(cat_key == "devolucion"),
            )

        self.sku_filter_path = None
        self.sku_filter_clear_btn = ft.IconButton(
            icon=ft.Icons.CLOSE,
            icon_size=14,
            height=24,
            width=24,
            on_click=self._quitar_sku_filter,
            visible=False,
            tooltip="Quitar filtro SKU",
        )
        self.lbl_sku_filter = ft.Text(
            "Ninguno", size=12, color=G360Theme.text_muted_color(), expand=True
        )

        # Stock file controls (for diferencia_stock): un archivo por SKU con
        # CANTIDAD + PRECIO_BASE + descuentos (opcional: solo cantidades).
        self.lbl_stock_cliente = ft.Text(
            "Ninguno", size=12, color=G360Theme.text_muted_color(), expand=True
        )
        self.stock_cliente_clear_btn = ft.IconButton(
            icon=ft.Icons.CLOSE,
            icon_size=14,
            height=24,
            width=24,
            on_click=self._quitar_stock_cliente,
            visible=False,
            tooltip="Quitar archivo de cantidades",
        )
        self.stock_cliente_path = None
        self.desc_file_path = None
        self.lbl_desc_file = ft.Text("Ninguno", size=12, color=G360Theme.text_muted_color())

        self.skus_table_sf = ft.DataTable(
            columns=[
                ft.DataColumn(ft.Text("SKU", size=10, weight="bold")),
                ft.DataColumn(ft.Text("ARTÍCULO", size=10, weight="bold")),
                ft.DataColumn(ft.Text("CANT.", size=10, weight="bold")),
                ft.DataColumn(ft.Text("P.U. FACT.", size=10, weight="bold")),
                ft.DataColumn(ft.Text("TOTAL FACT.", size=10, weight="bold")),
                ft.DataColumn(ft.Text("INCLUIR", size=10, weight="bold")),
            ],
            column_spacing=G360Theme.SPACE_MD,
            heading_row_height=32,
            heading_row_color=ft.Colors.with_opacity(0.2, self.app.G360_ACCENT),
            border_radius=G360Theme.RADIUS_CONTROL,
            horizontal_lines=ft.BorderSide(0.5, G360Theme.border_subtle_color()),
        )
        self.skus_table_container = ft.Container(
            content=ft.Column(
                [
                    ft.Row(
                        [
                            G360Theme.section_header(
                                ft.Icons.INVENTORY_OUTLINED, "SKU DE LA FACTURA"
                            ),
                            ft.FilledButton(
                                ft.Text("Marcar todas"),
                                on_click=self._marcar_todas_sf,
                                height=G360Theme.BTN_HEIGHT_XS,
                                style=ft.ButtonStyle(
                                    padding=ft.Padding.symmetric(horizontal=G360Theme.SPACE_SM),
                                    shape=ft.RoundedRectangleBorder(radius=G360Theme.RADIUS_CHIP),
                                ),
                            ),
                            ft.FilledButton(
                                ft.Text("Desmarcar todas"),
                                on_click=self._desmarcar_todas_sf,
                                height=G360Theme.BTN_HEIGHT_XS,
                                style=ft.ButtonStyle(
                                    padding=ft.Padding.symmetric(horizontal=G360Theme.SPACE_SM),
                                    shape=ft.RoundedRectangleBorder(radius=G360Theme.RADIUS_CHIP),
                                ),
                            ),
                        ],
                        spacing=G360Theme.SPACE_SM,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Container(
                        content=ft.Row([self.skus_table_sf], scroll=ft.ScrollMode.ALWAYS),
                        border_radius=G360Theme.RADIUS_CHIP,
                    ),
                ],
                spacing=6,
            ),
            visible=False,
            padding=G360Theme.SPACE_MD,
            border_radius=G360Theme.RADIUS_CONTROL,
            bgcolor=G360Theme.surface_color(),
            border=ft.Border.all(1, G360Theme.border_subtle_color()),
        )

        self.btn_ejecutar = G360Theme.accent_button(
            "Ejecutar reconocimiento",
            ft.Icons.ROCKET_LAUNCH_ROUNDED,
            on_click=self._ejecutar,
            disabled=True,
            # 70% del ancho por defecto del helper (450): en la barra sticky
            # dos botones de 450 sumaban 900 y empujaban el resto fuera de la
            # ventana minima (950). A 300 el texto sigue cabiendo y la barra
            # completa entra en los 886px utiles con margen para el hint.
            width=300,
        )
        # Paso final (2 de 2): genera los expedientes desde el resultado ya
        # calculado. Vive en la barra sticky junto al Ejecutar para que la
        # secuencia se lea de un golpe. Antes habia uno por tab de cliente y
        # TODOS generaban lo mismo (`_tarea_generar_expediente` usa el
        # `self.resultado` completo y `generar_expediente` ya separa por
        # cliente): con 3 clientes eran 3 botones identicos.
        self.btn_gen_exp = G360Theme.accent_button(
            "Generar expediente",
            ft.Icons.FOLDER_SHARED_OUTLINED,
            on_click=self._generar_expediente,
            disabled=True,
            width=300,  # 70% del ancho por defecto (ver btn_ejecutar)
        )
        self.lbl_ejecutar_hint = ft.Text(
            "Busca y aplica el historial del caso para comenzar.",
            size=G360Theme.TYPE_BODY,
            color=G360Theme.text_muted_color(),
        )

        self.lbl_total_nc = ft.Text(
            "S/ 0.00", size=G360Theme.TYPE_DISPLAY, weight=ft.FontWeight.W_900, color=self.app.G360_ACCENT
        )
        self.lbl_skus = ft.Text("0 SKU", size=14, color=G360Theme.text_muted_color())
        self.lbl_alertas_count = ft.Text("0 alertas", size=14, color=G360Theme.text_muted_color())
        self._result_sort_col = None
        self._result_sort_asc = False
        # Card propia del resultado: antes era un contenedor pelado al final de
        # una columna muy larga y se confundia con el resto. Con encabezado se
        # revisa puntual y completo, y ademas los toggles de visible que hace el
        # flujo siguen funcionando porque viven en la card.
        self._result_panel = ft.Container(visible=False, padding=ft.Padding.only(top=G360Theme.SPACE_XS))
        self.resultados_container = ft.Container(
            key="g360_resultados",
            visible=False,
            content=G360Theme.card(
                ft.Column(
                    [
                        ft.Row(
                            [
                                ft.Icon(
                                    ft.Icons.SUMMARIZE_OUTLINED,
                                    size=G360Theme.ICON_FEATURE,
                                    color=G360Theme.accent_color(),
                                ),
                                ft.Column(
                                    [
                                        G360Theme.card_title("Resultado del reconocimiento"),
                                        G360Theme.subtitle(
                                            "Vista previa del cálculo por cliente y generación del expediente."
                                        ),
                                    ],
                                    spacing=G360Theme.SPACE_XS,
                                    expand=True,
                                ),
                            ],
                            spacing=10,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                        self._result_panel,
                    ],
                    spacing=G360Theme.SPACE_MD,
                )
            ),
        )

        self._result_audit_btn = self._crear_btn_auditoria()

        self.aplicar_toggles: dict[str, ft.Checkbox] = {}

        # Un set de controles de resultados POR CLIENTE (la clave None es el
        # panel unico, para el caso de un solo cliente). Antes habia una sola
        # tabla compartida: un control de Flet no puede estar en dos lugares
        # del arbol, asi que en multi-cliente los tabs se pisaban y solo se
        # veia el ultimo cliente pintado.
        self._result_controles_por_cliente = {}
        self._btn_expediente_enabled = False
        self._activar_controles_resultado(None)

    def _crear_controles_resultado(self) -> dict:
        """Set nuevo de controles del panel de resultados (tabla y acciones)."""
        tabla = ft.DataTable(
            columns=[],
            rows=[],
            column_spacing=15,
            heading_row_height=35,
            heading_row_color=ft.Colors.with_opacity(0.2, self.app.G360_ACCENT),
            border_radius=G360Theme.RADIUS_CONTROL,
            horizontal_lines=ft.BorderSide(0.5, G360Theme.border_subtle_color()),
        )
        btn_mas = ft.FilledButton(
            ft.Text("Ver más filas"),
            icon=ft.Icons.UNFOLD_MORE,
            style=ft.ButtonStyle(
                bgcolor=G360Theme.with_opacity(0.15, G360Theme.ACCENT),
                color=G360Theme.accent_text_color(),
                shape=ft.RoundedRectangleBorder(radius=G360Theme.RADIUS_CHIP),
                padding=ft.Padding.symmetric(horizontal=G360Theme.SPACE_LG, vertical=6),
            ),
            visible=False,
            height=G360Theme.BTN_HEIGHT_SM,
            on_click=self._result_load_more,
        )
        return {
            "tabla": tabla,
            "btn_mas": btn_mas,
            "table_wrap": ft.Container(
                content=ft.Row([tabla], scroll=ft.ScrollMode.ALWAYS),
                padding=15,
                border_radius=G360Theme.RADIUS_CARD,
                bgcolor=G360Theme.surface_variant_color(),
                border=ft.Border.all(1, G360Theme.border_subtle_color()),
            ),
            # Column (no Row): los hijos de un Row se miden con ancho
            # infinito y el banner interior (Row scroll=ft.ScrollMode.AUTO) no envuelve
            # nunca; en Column el ancho viene acotado y el texto largo
            # (aviso ND) baja de linea en vez de desbordar.
            "warn_row": ft.Column(
                [],
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=20,
                visible=False,
            ),
            "load_more_row": ft.Row([btn_mas], alignment=ft.MainAxisAlignment.CENTER, spacing=20),
            "btn_row": ft.Row(
                [
                    # Solo la acción secundaria del panel. El paso final
                    # ("Generar expediente") vive en la barra sticky: es
                    # global, y repetido por tab era redundante.
                    self._crear_btn_auditoria(),
                ],
                alignment=ft.MainAxisAlignment.CENTER,
                spacing=20,
            ),
        }

    def _toggle_audit_panel(self, _=None):
        """Muestra/oculta el panel de auditoria del tab visible."""
        if not hasattr(self, "_result_summary"):
            return
        pri = self._result_summary
        if not pri or len(getattr(pri, "controls", [])) <= 2:
            return
        panel = pri.controls[2]
        if panel is None:
            return
        panel.visible = not getattr(panel, "visible", True)
        try:
            activo = getattr(self, "_result_btn_row", None)
            lbl = activo.controls[1].content.controls[-1]
            lbl.value = "Ocultar auditoría" if panel.visible else "Mostrar auditoría"
        except Exception:
            pass
        if self.app.page:
            self.app.page.update()

    @property
    def btn_expediente(self):
        """Boton 'Generar expediente' (unico, en la barra sticky).

        Antes era una propiedad que resolvia el boton del tab visible, porque
        habia uno por cliente. Ahora es un solo control global.
        """
        return getattr(self, "btn_gen_exp", None)

    def _crear_btn_auditoria(self) -> ft.FilledButton:
        """Boton 'Auditoria NC' de un set de resultados (mismo comportamiento global)."""
        return G360Theme.ghost_button(
            "Auditoría NC",
            icon=ft.Icons.REPORT,
            on_click=self._toggle_audit_panel,
        )

    def _set_btn_expediente(self, enabled: bool):
        """Habilita/deshabilita el paso final (boton unico de la barra sticky).

        Antes recorría los tabs porque el botón vivía dentro del panel de cada
        cliente. Ahora es uno solo, global: `_tarea_generar_expediente` usa el
        `self.resultado` completo y `generar_expediente` separa por cliente.
        """
        self._btn_expediente_enabled = enabled
        btn = getattr(self, "btn_gen_exp", None)
        if btn is not None:
            btn.disabled = not enabled

    def _activar_controles_resultado(self, cliente_id):
        """Apunta los atributos de los handlers al set de controles de un cliente.

        ``cliente_id=None`` es el set global (panel unico). Los handlers
        (ordenar, ver más, auditar, generar expediente) siempre operan sobre
        el set activo, que es el del tab visible.
        """
        sets = getattr(self, "_result_controles_por_cliente", None)
        if sets is None:
            sets = self._result_controles_por_cliente = {}
        if cliente_id not in sets:
            sets[cliente_id] = self._crear_controles_resultado()
        activo = sets[cliente_id]
        # El paso final es global (barra sticky): el set por cliente ya no lo
        # lleva, asi que no hay nada que sincronizar aqui.
        self.resultados_table = activo["tabla"]
        self._result_load_more_btn = activo["btn_mas"]
        self._result_table_wrap = activo["table_wrap"]
        self._result_warn_row = activo["warn_row"]
        self._result_load_more_row = activo["load_more_row"]
        self._result_btn_row = activo["btn_row"]
        self._result_cliente_activo = cliente_id
        return activo

    def _construir_tipo_selector(self):
        """Dropdown de los 8 casos canónicos (sin agrupar por familia)."""
        opciones = []
        for key in ORDEN_CASOS:
            caso = CATALOGO[key]
            opciones.append(
                ft.dropdown.Option(
                    key=key,
                    text=f"{key}  ·  {caso.label}",
                )
            )
        self.tipo_dropdown.options = opciones
        self.tipo_dropdown.value = "DC"
        self.tipo_actual = "DC"

    def _renderizar_ui(self):
        # Resolve catalog case from legacy tipo_actual (for backward compat)
        caso_cfg = self._caso_de_tipo()
        self._renderizar_config(caso_cfg)
        layout = self._construir_layout(caso_cfg)
        # Solo pisa el contenido si se esta en la vista sustento: estando en
        # reporte, reconstruir parametros no debe sacar al usuario de ahi.
        if getattr(self, "_vista_actual", "sustento") == "sustento":
            self.container.content = layout

    def _renderizar_config(self, tipo_cfg):
        config_cols = []
        # La modalidad se presenta junto al selector del caso; aquí se
        # conservan solo los parámetros que modifican el cálculo.
        self.modalidad_radio.content = ft.Row(
            [
                ft.Radio(
                    value=MODALIDAD_INDIVIDUAL,
                    label="Individual — por factura",
                    disabled=MODALIDAD_INDIVIDUAL not in tipo_cfg.get("modalidades", ()),
                ),
                ft.Radio(
                    value=MODALIDAD_CONSOLIDADO,
                    label="Consolidado — varias facturas",
                    disabled=MODALIDAD_CONSOLIDADO not in tipo_cfg.get("modalidades", ()),
                ),
            ],
            spacing=G360Theme.SPACE_MD,
        )
        # Configuración histórica por documento (heredada del caso).
        config_cols.append(self._build_historico_section(tipo_cfg))
        # PERÍODO: solo visible si NO hay fragmento (filtro ya aplicado por busqueda)
        if tipo_cfg.get("tiene_periodo", False):
            self._periodo_row.visible = self._hist_fragmento is None
            config_cols.append(G360Theme.section_header(ft.Icons.DATE_RANGE_OUTLINED, "PERIODO"))
            config_cols.append(self._periodo_row)
        if tipo_cfg.get("tiene_mecanica", False):
            config_cols.append(G360Theme.section_header(ft.Icons.TUNE_OUTLINED, "MECANICA"))
            config_cols.append(
                ft.Row([self.mecanica_dropdown, self.mecanica_personalizada], spacing=10)
            )
        if tipo_cfg.get("tiene_meta", False):
            config_cols.append(
                G360Theme.section_header(ft.Icons.TRENDING_UP_OUTLINED, "META Y REBATE")
            )
            config_cols.append(
                ft.Row(
                    [
                        self.meta_monto,
                        self.rebate_pct,
                    ],
                    spacing=10,
                )
            )

        if self._tipo_incluye("feria_preventa"):
            config_cols.append(ft.Divider(height=10, color="transparent"))
            config_cols.append(
                G360Theme.section_header(ft.Icons.SORT_OUTLINED, "ORDEN DE ASIGNACIÓN")
            )
            config_cols.append(self.sort_mode_radio)
            config_cols.append(self.chk_forzar_cant)
            config_cols.append(self.fp_desde)
            config_cols.append(self.fp_hasta)

        if self._tipo_incluye("rebate_volumen"):
            config_cols.append(ft.Divider(height=10, color="transparent"))
            self._actualizar_lineas()
            config_cols.append(
                G360Theme.section_header(
                    ft.Icons.CATEGORY_OUTLINED, "LÍNEAS DE PRODUCTO (seleccionar una o más)"
                )
            )
            config_cols.append(
                ft.Row(
                    [
                        self.linea_select_all_btn,
                        self.linea_clear_btn,
                    ],
                    spacing=G360Theme.SPACE_SM,
                )
            )
            config_cols.append(self.linea_checkbox_container)
            config_cols.append(ft.Divider(height=10, color="transparent"))
            config_cols.append(
                G360Theme.section_header(
                    ft.Icons.REQUEST_QUOTE_OUTLINED, "NC/ND A INCLUIR EN CÁLCULO"
                )
            )
            config_cols.append(
                ft.Row(
                    list(self.categoria_nc_checkboxes.values()),
                    spacing=10,
                    scroll=ft.ScrollMode.AUTO,
                )
            )

        if self._tipo_incluye("descuento_precio"):
            config_cols.append(ft.Divider(height=10, color="transparent"))
            config_cols.append(
                G360Theme.section_header(
                    ft.Icons.PERCENT_OUTLINED, "DESCUENTO GLOBAL (alternativo al archivo por SKU)"
                )
            )
            config_cols.append(self.descuento_pct)
            config_cols.append(self.motivo_descuento)

        if self._tipo_incluye(
            "diferencia_precio", "diferencia_cantidad", "diferencia_stock", "devolucion_fisica"
        ):
            config_cols.append(ft.Divider(height=10, color="transparent"))
            config_cols.append(
                G360Theme.section_header(
                    ft.Icons.SORT_OUTLINED,
                    "ORDEN DE ASIGNACIÓN (cómo se reparte la cantidad contra las facturas)",
                )
            )
            config_cols.append(self.sort_mode_dc_radio)

        # Justificación y observaciones: viven en la columna izquierda del
        # Bloque B (ver _contenido_justificacion), ya no aquí al final.
        config_cols.append(ft.Divider(height=8, color="transparent"))
        config_cols.append(G360Theme.section_header(ft.Icons.TUNE_OUTLINED, "OPCIONES DE CÁLCULO"))
        config_cols.append(self.chk_ocultar_cero)
        config_cols.append(self.chk_gen_nd)
        config_cols.append(self.chk_solo_ndb)
        self.config_container.content = (
            ft.Column(config_cols, spacing=G360Theme.SPACE_SM) if config_cols else ft.Text("")
        )

    def _build_historico_section(self, tipo_cfg: dict) -> ft.Container | None:
        """Configura por separado documentos visibles y documentos calculados."""
        hcfg = getattr(self, "_historico_config", None)
        if hcfg is None:
            historico_default = tipo_cfg.get("historico_default", {})
            hcfg = HistorialConfig(**{k: tuple(v) for k, v in historico_default.items()})
        self.historico_incluir_ctrls.clear()
        self.historico_calc_ctrls.clear()
        notas_calculo_soportadas = self._tipo_incluye(
            "diferencia_precio", "diferencia_stock", "descuento_precio", "feria_preventa"
        )
        rows = [
            ft.Row(
                [
                    ft.Text(
                        "Documento",
                        size=G360Theme.TYPE_SUBTITLE,
                        weight=ft.FontWeight.W_600,
                        color=G360Theme.text_muted_color(),
                        expand=True,
                    ),
                    ft.Text(
                        "Mostrar",
                        size=G360Theme.TYPE_SUBTITLE,
                        weight=ft.FontWeight.W_600,
                        color=G360Theme.text_muted_color(),
                        width=105,
                    ),
                    ft.Text(
                        "Calcular",
                        size=G360Theme.TYPE_SUBTITLE,
                        weight=ft.FontWeight.W_600,
                        color=G360Theme.text_muted_color(),
                        width=105,
                    ),
                ],
                spacing=G360Theme.SPACE_SM,
            )
        ]
        for doc in DOC_HISTORICO:
            label = DOC_HISTORICO_LABEL[doc]
            chk_incl = control_factory.checkbox(
                "Incluir",
                value=hcfg.incluir(doc),
                tooltip=f"Incluir {label} en la vista y exportación",
                on_change=self._guardar_historico_config_desde_checks,
            )
            chk_calc = control_factory.checkbox(
                "Usar",
                value=hcfg.considerar(doc),
                # Excepción documentada: la columna Calcular es un semántico
                # propio (entra en el cálculo), verde en vez del acento.
                active_color=G360Theme.SUCCESS,
                tooltip=(
                    f"Considerar {label} en el cálculo del caso"
                    if doc == "facturas" or notas_calculo_soportadas
                    else "Este caso solo muestra y audita NC/NDB; no las aplica al cálculo"
                ),
                disabled=(
                    doc != "facturas"
                    and (
                        not notas_calculo_soportadas
                        or self.modalidad_actual == MODALIDAD_CONSOLIDADO
                    )
                ),
                on_change=self._guardar_historico_config_desde_checks,
            )
            self.historico_incluir_ctrls[doc] = chk_incl
            self.historico_calc_ctrls[doc] = chk_calc
            rows.append(
                ft.Row(
                    [
                        ft.Text(label, size=12, expand=True, color=G360Theme.text_primary_color()),
                        ft.Container(chk_incl, width=105),
                        ft.Container(chk_calc, width=105),
                    ],
                    spacing=G360Theme.SPACE_SM,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                )
            )
        return ft.Column(
            [
                G360Theme.section_header(ft.Icons.HISTORY_OUTLINED, "DOCUMENTOS DEL HISTORIAL"),
                ft.Text(
                    "Mostrar en el expediente no implica usar en el cálculo.",
                    size=G360Theme.TYPE_BODY,
                    color=G360Theme.text_muted_color(),
                ),
                *(
                    [
                        ft.Text(
                            "En consolidado las NC/NDB se detallan para revisión, "
                            "pero no ajustan cantidades ni precios.",
                            size=G360Theme.TYPE_BODY,
                            color=G360Theme.text_muted_color(),
                        )
                    ]
                    if self.modalidad_actual == MODALIDAD_CONSOLIDADO
                    else [
                        ft.Text(
                            "En este caso las NC/NDB se muestran y auditan, pero "
                            "no se aplican al cálculo automáticamente.",
                            size=G360Theme.TYPE_BODY,
                            color=G360Theme.text_muted_color(),
                        )
                    ]
                    if not notas_calculo_soportadas
                    else []
                ),
                *rows,
            ],
            spacing=G360Theme.SPACE_XS,
        )

    def _construir_card_workflow(self, titulo, subtitulo, icono, secciones, accion=None):
        """Card de una etapa del flujo: encabezado + secciones + acción opcional.

        El flujo se parte en dos cards ("Preparar expediente" y "Datos y
        sustento") en vez de una sola con cuatro secciones apiladas: con todo
        dentro de la misma caja no se distinguía dónde terminaba la
        definición del caso y empezaba la carga de datos.
        """
        cuerpo = [
            ft.Row(
                [
                    ft.Icon(icono, size=G360Theme.ICON_FEATURE, color=G360Theme.accent_color()),
                    ft.Column(
                        [
                            G360Theme.card_title(titulo),
                            G360Theme.subtitle(subtitulo),
                        ],
                        spacing=G360Theme.SPACE_XS,
                        expand=True,
                    ),
                ],
                spacing=10,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            ft.Divider(height=1, color=G360Theme.border_subtle_color()),
        ]
        cuerpo.extend(secciones)
        if accion is not None:
            cuerpo.append(ft.Divider(height=1, color=G360Theme.border_subtle_color()))
            cuerpo.append(accion)
        return G360Theme.card(ft.Column(cuerpo, spacing=G360Theme.SPACE_MD))

    def _construir_layout(self, tipo_cfg):
        from src.ui.widgets.workflow_section import workflow_section

        # ── Bloque B: 2 columnas ──
        # Izquierda define el caso (parámetros + justificación); derecha carga
        # los datos (filtros + insumos). Antes iban apiladas en dos cards
        # ("Preparar expediente" / "Datos y sustento"): el scroll vertical
        # crecía con aire y la relación parámetros↔datos no se veía de un golpe.
        izq = ft.Column(
            [
                workflow_section(
                    "Caso y modalidad",
                    ft.Icons.CATEGORY_OUTLINED,
                    self._contenido_seleccion_caso(tipo_cfg),
                    description="Elige qué reconocimiento generar y cómo se agrupará.",
                    step=1,
                ),
                workflow_section(
                    "Justificación y observaciones",
                    ft.Icons.EDIT_NOTE_OUTLINED,
                    self._contenido_justificacion(),
                    description="Texto que viaja al Informe (DOCX) del expediente.",
                    step=2,
                ),
            ],
            spacing=G360Theme.SPACE_MD,
            expand=1,
        )
        der = ft.Column(
            [
                workflow_section(
                    "Datos del caso",
                    ft.Icons.DATA_EXPLORATION_OUTLINED,
                    self._construir_seccion_datos(),
                    description="Busca y delimita el historial que sustentará el cálculo.",
                    step=3,
                ),
                self._construir_seccion_insumos(tipo_cfg),
            ],
            spacing=G360Theme.SPACE_MD,
            expand=1,
        )

        definicion = self._construir_card_workflow(
            "Definición del caso",
            "Define el caso, acota el historial y completa sus insumos.",
            ft.Icons.DESIGN_SERVICES_OUTLINED,
            [
                ft.Row(
                    [izq, der],
                    spacing=G360Theme.SPACE_XL,
                    vertical_alignment=ft.CrossAxisAlignment.START,
                ),
                self._construir_seccion_configuracion(),
            ],
        )

        # Orden de flujo (zona sustento): contexto (DB) -> entradas (caso,
        # datos) -> salida (resultado). El Reporte de compras NO vive aca:
        # es otra vista (ver `_raiz_reporte`); antes compartia el scroll y
        # las zonas se mezclaban. Cuando no hay resultados el contenedor
        # esta invisible y no ocupa lugar; tras ejecutar, el scroll
        # automatico lleva a resultados (ver `_desplazar_a_resultados`).
        self._workflow_scroll = ft.Column(
            [
                # async_: el primer db_card_info() con cache frio puede tardar
                # segundos (COUNT + MIN/MAX + resumen meses sobre ~2.8M filas).
                # Sincrono congelaba el build entero; en background la card
                # pinta "Calculando…" y se llena sola al terminar el hilo.
                self._construir_card_db(async_=True),
                self._construir_strip_captura(),
                definicion,
                self.resultados_container,
            ],
            scroll=ft.ScrollMode.AUTO,
            spacing=14,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        )

        # ── Barra inferior accionable (sticky) ──
        # Secuencia de 2 pasos visible de un golpe: hint de validacion +
        # Ejecutar (1) -> Generar expediente (2). Ambos viven fuera del
        # scroll: antes el boton final estaba al final de un scroll largo y
        # quedaba enterrado. El hint ya es el resumen ("Datos e insumos
        # listos…" / "⚠ Falta…") que los handlers repintan con su color.
        self._sticky_bar = ft.Container(
            content=ft.Row(
                [
                    # expand en el hint: sin esto el texto de validacion (que
                    # llega a 51 caracteres) empuja los dos botones fuera de la
                    # ventana en vez de recortarse. Los botones son el paso 1
                    # y 2 del flujo y no pueden perder visibilidad.
                    ft.Container(content=self.lbl_ejecutar_hint, expand=True),
                    self.btn_ejecutar,
                    self.btn_gen_exp,
                ],
                spacing=G360Theme.SPACE_MD,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            padding=ft.Padding.symmetric(horizontal=G360Theme.SPACE_LG, vertical=10),
            bgcolor=G360Theme.surface_color(),
            border=ft.Border.only(top=ft.BorderSide(1, G360Theme.border_subtle_color())),
        )

        # La barra fija va FUERA del scroll: el contenido scrollea encima y
        # la barra permanece a la vista (Column raiz de dos pisos).
        #
        # Raices por zona: el contenedor de la vista es un Column SCROLLEABLE
        # (ver `build`), asi que un hijo con expand=1 dentro no tiene altura
        # que expandir. Por eso la barra sticky y el raiz de reporte van en
        # columnas SIN expand, y el scroll se lleva el alto disponible.
        # Alternar zonas monta una raiz u otra sin reconstruir nada.
        self._raiz_sustento = ft.Column(
            [
                ft.Container(content=self._workflow_scroll, expand=True),
                self._sticky_bar,
            ],
            spacing=0,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        )
        return self._raiz_sustento

    def _raiz_reporte(self) -> ft.Column:
        """Raiz de la vista Reporte: volver + card del reporte.

        Se construye UNA vez y se reutiliza (la card del panel se cachea
        sola): alternar vistas solo cambia que raiz esta montada, ningun
        control vive en dos padres a la vez.

        El scroll vertical vive AQUI (columna interna con scroll, patron
        sustento): `build` crea un Column scrolleable pero `_renderizar_ui`
        y `mostrar_reporte` lo reemplazan por esta raiz, asi que sin scroll
        propio la vista queda estatica con overflow y la parte baja
        (previews) nunca se alcanza. La raiz sigue sin `expand`
        (test_cambio_de_zona); el que se expande es el Container interno,
        que acota el alto del scroll al alto disponible del contenedor.
        """
        raiz = getattr(self, "_reporte_root", None)
        if raiz is None:
            volver = G360Theme.ghost_button(
                "Volver al sustento",
                ft.Icons.ARROW_BACK_OUTLINED,
                on_click=lambda _: self.mostrar_sustento(),
            )
            self._reporte_scroll = ft.Column(
                [
                    ft.Row([volver], alignment=ft.MainAxisAlignment.START),
                    self.reporte_panel.construir_card(),
                ],
                spacing=14,
                horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
                scroll=ft.ScrollMode.AUTO,
            )
            self._reporte_root = raiz = ft.Column(
                [ft.Container(content=self._reporte_scroll, expand=True)],
                spacing=0,
                horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
            )
        return raiz

    def _contenido_seleccion_caso(self, tipo_cfg: dict) -> ft.Control:
        """Selector de caso y modalidad, separado del resto de parámetros."""
        resultado = tipo_cfg.get("resultado", "NC")
        badge = ft.Container(
            content=ft.Row(
                [
                    ft.Icon(
                        ft.Icons.RECEIPT_LONG_OUTLINED, size=G360Theme.ICON_INLINE, color=G360Theme.accent_text_color()
                    ),
                    ft.Text(
                        f"Genera {resultado}",
                        size=G360Theme.TYPE_SUBTITLE,
                        weight=ft.FontWeight.W_600,
                        color=G360Theme.accent_text_color(),
                    ),
                ],
                spacing=5,
            ),
            bgcolor=G360Theme.accent_soft_color(0.10),
            padding=ft.Padding.symmetric(horizontal=10, vertical=7),
            border_radius=10,
        )
        return ft.Column(
            [
                # Par simetrico con "Modalidad": antes el tipo no tenia
                # encabezado y la seccion se leia desbalanceada.
                G360Theme.section_header(ft.Icons.DESCRIPTION_OUTLINED, "Tipo de caso"),
                ft.Row(
                    [self.tipo_dropdown, badge],
                    spacing=G360Theme.SPACE_MD,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ft.Text(
                    tipo_cfg.get("descripcion", "") or tipo_cfg.get("label", ""),
                    size=12,
                    color=G360Theme.text_muted_color(),
                ),
                G360Theme.section_header(ft.Icons.APPS_OUTLINED, "Modalidad"),
                self.modalidad_radio,
            ],
            spacing=10,
        )

    def _construir_seccion_configuracion(self) -> ft.Column:
        """Parámetros de cálculo e historial, fuera del selector del caso."""
        from src.ui.widgets.workflow_section import workflow_section

        return workflow_section(
            "Configuración del caso",
            ft.Icons.TUNE_OUTLINED,
            self.config_container,
            description="Ajusta documentos, período y reglas propias del cálculo.",
            step=5,
        )

    def _contenido_justificacion(self) -> ft.Control:
        """Antecedentes y observaciones: texto que viaja al Informe (DOCX).

        Vive en la columna izquierda del Bloque B, junto a la definición del
        caso — el usuario escribe el sustento mientras define, no al final
        del scroll.
        """
        return ft.Column(
            [self.antecedentes, self.observaciones],
            spacing=G360Theme.SPACE_SM,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        )

    def _actualizar_rango_fechas_fp(self):
        if self.df_historial is None:
            return
        df = self.df_historial
        if "FECHA" not in df.columns or df["FECHA"].dropna().empty:
            return
        min_f = df["FECHA"].min()
        max_f = df["FECHA"].max()
        self.fp_desde.first_date = min_f
        self.fp_desde.last_date = max_f
        self.fp_hasta.first_date = min_f
        self.fp_hasta.last_date = max_f

    @safe_handler
    def _actualizar_lineas(self):
        if self.df_historial is None or "LINEA" not in self.df_historial.columns:
            self.linea_checkbox_container.visible = False
            return
        df = self.df_historial
        cliente = self.cliente_dropdown_pb.value
        if cliente and "CLIENTE" in df.columns:
            df = df[df["CLIENTE"].astype(str).str.strip() == cliente.strip()]
        vendedor_id = self.vendedor_dropdown.value
        if vendedor_id and "COD_VENDEDOR" in df.columns:
            df = df[df["COD_VENDEDOR"].astype(str).str.strip() == vendedor_id.strip()]
        lineas = sorted(df["LINEA"].dropna().unique())
        prev_values = {name: cb.value for name, cb in self.linea_checkboxes.items()}
        checks = []
        self.linea_checkboxes.clear()
        for linea in lineas:
            cb = control_factory.checkbox(
                linea,
                value=prev_values.get(linea, False),
                on_change=self._on_linea_toggle,
            )
            self.linea_checkboxes[linea] = cb
            checks.append(cb)
        if checks:
            self.linea_checkbox_container.content = ft.Column(
                checks, spacing=G360Theme.SPACE_XS, scroll=ft.ScrollMode.AUTO
            )
            self.linea_checkbox_container.visible = True
        else:
            self.linea_checkbox_container.visible = False

    def _panel_red(self, page):
        """Construye el contenido de la pestaña 'Red' (escanear/copiar/compartir).

        Retorna (content, on_open): on_open lanza el escaneo tras montar.
        """
        import flet as ft
        from src.core.db_network import scan_network_for_db, copy_db_network
        from src.core import ventas_db

        has_db = ventas_db.db_exists()

        self.lbl_red_status = ft.Text(
            "Escaneando red...", size=12, color=G360Theme.text_muted_color()
        )
        self.lst_red_results = ft.Column([], spacing=G360Theme.SPACE_XS, scroll=ft.ScrollMode.AUTO, expand=True)
        self.btn_red_copy = ft.FilledButton(
            ft.Text("Copiar DB seleccionada"), icon=ft.Icons.DOWNLOAD, height=G360Theme.BTN_HEIGHT, disabled=True
        )
        self.btn_red_refresh = ft.OutlinedButton(content=ft.Text("Refrescar"), height=G360Theme.BTN_HEIGHT)
        self.btn_red_share = ft.OutlinedButton(
            ft.Text("📤 Compartir mi DB en red"),
            height=G360Theme.BTN_HEIGHT,
            visible=has_db,
            tooltip="Configura un share SMB para que otros usuarios te copien",
        )

        # ── Instrucciones de compartir (solo si tiene DB) ──
        share_help = ft.Container(
            content=ft.Column(
                [
                    ft.Row(
                        [
                            ft.Icon(ft.Icons.INFO_OUTLINED, size=G360Theme.ICON_ACTION, color=G360Theme.ACCENT),
                            ft.Text(
                                "¿Quieres compartir tu historial con un compañero?",
                                size=12,
                                weight=ft.FontWeight.W_600,
                            ),
                        ],
                        spacing=6,
                    ),
                    ft.Text(
                        "Para compartir tu DB, tu compañero debe ejecutar estos pasos:\n"
                        "1. Crear un share en tu PC (ejecutar como admin):\n"
                        f'   net share g360-erp-nc-sustentor="{ventas_db.db_path().parent}" /grant:Everyone,FULL\n'
                        "2. Tu compañero abrirá «Fuentes» y escaneará su segmento.",
                        size=G360Theme.TYPE_BODY,
                        color=G360Theme.text_muted_color(),
                    ),
                ],
                spacing=G360Theme.SPACE_XS,
            ),
            padding=10,
            bgcolor=G360Theme.with_opacity(0.06, G360Theme.ACCENT),
            border_radius=10,
            visible=has_db,
        )

        # ── Escaneo con spinner global (no bloquea dialog) ──
        import threading

        results: list = []

        def _set_red_status(text: str, color=None):
            """Actualiza el texto de estado."""
            self.lbl_red_status.value = text
            self.lbl_red_status.color = color or G360Theme.text_muted_color()

        def do_scan(_):
            self.lst_red_results.controls.clear()
            self.btn_red_copy.disabled = True
            self.lbl_red_status.value = "Escaneando segmento de red… (puede tardar unos segundos)"
            self.lbl_red_status.color = G360Theme.warning_color()
            results.clear()
            scan_state = {"done": False}

            def scan_thread():
                try:
                    results.extend(scan_network_for_db())
                except Exception as ex:
                    _set_red_status(f"Error: {ex}", G360Theme.error_color())
                finally:
                    scan_state["done"] = True

            threading.Thread(target=scan_thread, daemon=True).start()

            def check_results():
                if not scan_state["done"]:
                    import threading as _th

                    _th.Timer(0.5, check_results).start()
                    return
                n = len(results)
                if n == 0:
                    _set_red_status(
                        "No se encontraron DBs en la red. "
                        "Pide a un compañero que comparta su historial siguiendo las instrucciones arriba.",
                        G360Theme.warning_color(),
                    )
                else:
                    _set_red_status(f"✅ Encontradas {n} base(s) en la red", G360Theme.ok_color())
                self.lst_red_results.controls.clear()
                for entry in results:
                    size_mb = entry.size_bytes / (1024 * 1024)
                    sel = ft.Radio(value=entry.path)
                    row = ft.Row(
                        [
                            sel,
                            ft.Icon(
                                ft.Icons.STORAGE_OUTLINED, size=G360Theme.ICON_ACTION, color=G360Theme.accent_2_color()
                            ),
                            ft.Text(entry.ip, size=12, weight=ft.FontWeight.W_600, expand=True),
                            ft.Text(
                                f"{size_mb:.1f} MB",
                                size=G360Theme.TYPE_SUBTITLE,
                                color=G360Theme.text_muted_color(),
                            ),
                            ft.Text(
                                entry.last_write[:10],
                                size=G360Theme.TYPE_SUBTITLE,
                                color=G360Theme.text_muted_color(),
                            ),
                        ],
                        spacing=6,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    )
                    self.lst_red_results.controls.append(row)
                self.btn_red_copy.disabled = False
                page.update()

            page.run_at_every(0.5, check_results)

        def on_copy(_):
            sel = next(
                (
                    r
                    for r in self.lst_red_results.controls
                    if isinstance(r, ft.Row) and r.controls[0].value
                ),
                None,
            )
            if not sel:
                return
            source = sel.controls[0].value
            dest = ventas_db.db_path()
            _set_red_status(f"📥 Copiando desde {source}...", G360Theme.warning_color())
            self.app.show_loading(f"Copiando {source.split('.')[-1]}...")
            page.update()

            def copy_thread():
                try:
                    result = copy_db_network(source, dest)
                    if result["success"]:
                        _set_red_status("✓ DB copiada exitosamente", G360Theme.ok_color())
                        self.app.show_snackbar(
                            f"DB copiada: {result['bytes_copied'] // 1024 // 1024} MB · "
                            f"{result.get('rows', 0):,} filas",
                            G360Theme.SUCCESS,
                        )
                        from src.core import ventas_db as vdb

                        vdb.populate_nc_asociadas()
                        vdb.refresh_agg_cliente_mes()
                        self._refrescar_card_db()
                    else:
                        _set_red_status(
                            f"Error: {result.get('error', 'unknown')}", G360Theme.error_color()
                        )
                except Exception as ex:
                    _set_red_status(f"Error: {ex}", G360Theme.error_color())
                self.app.hide_loading()
                page.update()

            threading.Thread(target=copy_thread, daemon=True).start()

        def on_share(_):
            """Abre cmd para ejecutar el comando net share."""
            import subprocess

            db_file = ventas_db.db_path()
            data_dir = db_file.parent
            cmd = f'net share g360-erp-nc-sustentor="{data_dir}" /grant:Everyone,FULL'
            try:
                subprocess.run(["cmd", "/C", cmd], check=False)
                _set_red_status(
                    "Share configurado. Comparte esta IP con tu compañero:\n"
                    f"  {data_dir}\n\n"
                    "Él debe abrir «Fuentes» y escanear su segmento.",
                    G360Theme.ok_color(),
                )
            except Exception as ex:
                _set_red_status(f"No se pudo abrir CMD: {ex}", G360Theme.error_color())
            page.update()

        content = ft.Column(
            [
                self.lbl_red_status,
                share_help,
                self.lst_red_results,
                ft.Row(
                    [
                        self.btn_red_refresh,
                        self.btn_red_share,
                        self.btn_red_copy,
                    ],
                    spacing=G360Theme.SPACE_SM,
                    alignment=ft.MainAxisAlignment.END,
                ),
            ],
            spacing=G360Theme.SPACE_SM,
            tight=True,
            scroll=ft.ScrollMode.AUTO,
        )
        self.btn_red_refresh.on_click = do_scan
        self.btn_red_copy.on_click = on_copy
        self.btn_red_share.on_click = on_share
        return content, (lambda: do_scan(None))

    def _abrir_dialogo_red(self, e):
        """Dialog independiente de Red (wrapper del panel reutilizable)."""
        import flet as ft

        page = self.app.page
        if page is None:
            self.app.show_snackbar("No hay página disponible", self.app.G360_ERROR)
            return
        content, on_open = self._panel_red(page)
        # AlertDialog NO acepta width (Flet 0.28): el ancho va en el contenido.
        # Antes estaba en el dialogo y reventaba al abrir ("no termina").
        dlg = ft.AlertDialog(
            title=ft.Row(
                [
                    ft.Icon(ft.Icons.LAN_OUTLINED, color=G360Theme.accent_2_color()),
                    ft.Text("Base de datos en red local", size=14, weight=ft.FontWeight.W_700),
                ],
                spacing=G360Theme.SPACE_SM,
            ),
            content=ft.Container(content=content, width=560),
            actions=[ft.TextButton(ft.Text("Cerrar"), on_click=lambda _: page.pop_dialog())],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        page.show_dialog(dlg)
        on_open()

    def _panel_resumen(self, page):
        """Pestaña Estado: DB local."""
        import flet as ft
        from src.core import ventas_db

        def _render(info: dict):
            if not info.get("exists") or not info.get("filas"):
                return ft.Column(
                    [
                        ft.Icon(ft.Icons.STORAGE, size=G360Theme.ICON_EMPTY, color=G360Theme.text_muted_color()),
                        ft.Text(
                            "Sin base de datos todavía",
                            size=13,
                            color=G360Theme.text_primary_color(),
                            weight=ft.FontWeight.W_600,
                        ),
                        ft.Text(
                            "Usa «Gestión» para importar un cartucho desde el productor Tauri "
                            "o para exportarlo y llevarlo a otra PC. "
                            "Para el día a día usa «Actualizar hoy».",
                            "o «Actualizar hoy» para llenar la ventana reciente desde la intranet.",
                            size=12,
                            color=G360Theme.text_muted_color(),
                        ),
                    ],
                    spacing=10,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                )
            fmin, fmax = info.get("fecha_min"), info.get("fecha_max")
            rows = [
                ("Filas", f"{info.get('filas', 0):,}"),
                ("Meses", str(info.get("meses", 0))),
                ("Clientes", f"{info.get('clientes', 0):,}"),
                ("Facturas", f"{info.get('facturas', 0):,}"),
                ("SKUs", f"{info.get('skus', 0):,}"),
                (
                    "Cobertura",
                    (fmin[:10] if fmin else "?") + "  →  " + (fmax[:10] if fmax else "?"),
                ),
                ("Tamaño", f"{info.get('size_mb', 0):.0f} MB"),
            ]
            return ft.Column(
                [
                    ft.Container(height=8),
                    ft.Column(
                        [
                            ft.Row(
                                [
                                    ft.Text(
                                        k,
                                        size=12,
                                        color=G360Theme.text_muted_color(),
                                        width=110,
                                    ),
                                    ft.Text(
                                        v,
                                        size=12,
                                        color=G360Theme.text_primary_color(),
                                        weight=ft.FontWeight.W_600,
                                    ),
                                ],
                                spacing=G360Theme.SPACE_SM,
                            )
                            for k, v in rows
                        ],
                        spacing=G360Theme.SPACE_SM,
                    ),
                ],
                spacing=G360Theme.SPACE_SM,
            )

        box = ft.Container(
            content=ft.Row(
                [
                    ft.ProgressRing(width=22, height=22, stroke_width=2),
                    ft.Text("Calculando estado…", size=12, color=G360Theme.text_muted_color()),
                ],
                spacing=G360Theme.SPACE_SM,
                alignment=ft.MainAxisAlignment.CENTER,
            ),
            padding=G360Theme.SPACE_MD,
            # `alignment` de ft.Container es un ft.Alignment (x/y), NO un
            # MainAxisAlignment: el enum suelto hace reventar el
            # EmbedJsonEncoder ("'mappingproxy' object has no attribute
            # '__dict__'") y un string llega al cliente Dart como String donde
            # espera Map. ft.alignment.center es Alignment(0, 0).
            alignment=ft.alignment.Alignment(0, 0),
        )

        def worker():
            try:
                info = ventas_db.db_card_info()
                box.content = _render(info)
                if page:
                    try:
                        box.update()
                        page.update()
                    except Exception as ex:
                        import logging

                        logging.getLogger("g360").exception("resumen page.update() fallo: %s", ex)
            except Exception:
                _logger.exception("resumen fallo")

        threading.Thread(target=worker, daemon=True).start()
        return box

    def _abrir_config_db(self, e, tab_inicial: int = 0):
        """Modal 'Configuración de DB': Estado/Intranet/Líneas/Fuentes/Compartir."""
        import flet as ft

        page = self.app.page
        if page is None:
            self.app.show_snackbar("No hay página disponible", self.app.G360_ERROR)
            return

        def _placeholder(msg="Cargando…"):
            return ft.Container(
                content=ft.Row(
                    [
                        ft.ProgressRing(width=18, height=18, stroke_width=2),
                        ft.Text(msg, size=12, color=G360Theme.text_muted_color()),
                    ],
                    spacing=G360Theme.SPACE_SM,
                    alignment=ft.MainAxisAlignment.CENTER,
                ),
                padding=G360Theme.SPACE_XL,
                alignment=ft.alignment.Alignment(0, 0),
            )

        # Tabs: Estado (local+servidor), Filtro XLS (legacy), Campos, Gestión.
        # (El placeholder "Reportes" se eliminó: nunca tuvo contenido real).
        built = [False, False, False, False]
        en_curso: set[int] = set()
        paneles = [
            ft.Container(content=ft.Text("Cargando…", size=12), padding=G360Theme.SPACE_MD, width=480),
            ft.Container(content=ft.Text("Cargando…", size=12), padding=G360Theme.SPACE_MD, width=380),
            ft.Container(content=ft.Text("Cargando…", size=12), padding=G360Theme.SPACE_MD, width=560),
            ft.Container(content=ft.Text("Cargando…", size=12), padding=G360Theme.SPACE_MD),
        ]

        tab_bar = ft.TabBar(
            tabs=[
                ft.Tab(label="Estado", icon=ft.Icons.ASSESSMENT),
                ft.Tab(label="Filtro XLS", icon=ft.Icons.CATEGORY_OUTLINED),
                ft.Tab(label="Campos", icon=ft.Icons.VIEW_COLUMN_OUTLINED),
                ft.Tab(label="Gestión", icon=ft.Icons.SOURCE_OUTLINED),
            ]
        )
        tab_bar_view = ft.TabBarView(controls=paneles, expand=True)

        builders = [
            (lambda: ft.Container(self._panel_resumen(page), padding=G360Theme.SPACE_MD, width=480)),
            (lambda: ft.Container(self._panel_lineas(page), padding=G360Theme.SPACE_MD, width=380)),
            (lambda: ft.Container(self._panel_campos(page), padding=G360Theme.SPACE_MD, width=560)),
            (lambda: ft.Container(self._panel_gestion(page), padding=G360Theme.SPACE_MD)),
        ]

        def _ensure(idx):
            """Construye el panel de la pestaña activa (una sola vez).

            En background: los paneles hacen trabajo sincrono de red/DB
            (Estado: card info; Lineas: distinct_lineas puede escanear ~28s
            en frio; Campos: cobertura; Gestion: snapshot). Sincrono, cada
            primer click en una pestaña congelaba el modal hasta terminar.
            Mientras construye, el placeholder 'Cargando…' queda visible.
            """
            if not 0 <= idx < len(built):
                return
            if built[idx] or idx in en_curso:
                return
            en_curso.add(idx)

            def task():
                try:
                    panel = builders[idx]()
                    paneles[idx] = panel
                    tab_bar_view.controls[idx] = panel
                    built[idx] = True
                    page.update()
                except Exception:
                    # built[idx] sigue False: el proximo click reintenta.
                    _logger.exception("config panel %s fallo", idx)
                finally:
                    en_curso.discard(idx)

            threading.Thread(target=task, daemon=True).start()

        def _on_tab_change(ev):
            try:
                idx = tabs.selected_index
            except Exception:
                idx = None
            if idx is None:
                return
            _ensure(idx)

        tabs = ft.Tabs(
            selected_index=tab_inicial,
            animation_duration=200,
            expand=True,
            length=4,
            content=ft.Column([tab_bar, tab_bar_view], expand=True, spacing=6),
            on_change=_on_tab_change,
        )
        dlg = ft.AlertDialog(
            title=ft.Row(
                [
                    ft.Icon(ft.Icons.SETTINGS_OUTLINED, color=self.app.G360_ACCENT),
                    ft.Text("Configuración", size=14, weight=ft.FontWeight.W_700),
                ],
                spacing=G360Theme.SPACE_SM,
            ),
            content=ft.Container(tabs, height=480, width=580),
            actions=[ft.TextButton(ft.Text("Cerrar"), on_click=lambda _: page.pop_dialog())],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        page.show_dialog(dlg)
        # Solo la pestaña activa se construye al abrir; el resto se construye
        # lazy al hacer clic en cada pestaña (_on_tab_change -> _ensure). Esto
        # evita que el build eager de todos los paneles (Gestión hace trabajo
        # síncrono de red/DB) congele la apertura del modal.
        _ensure(tab_inicial)

    def _panel_lineas(self, page):
        """Editor de la allowlist de líneas de producto (filtro de captura intranet).

        Puebla con TODAS las líneas presentes en la DB local
        (``ventas_db.distinct_lineas``) y marca con check las aprobadas
        (sufijo de 2 caracteres en ``allowed_lines``). Guardar persiste
        los sufijos aprobados en config.json -> allowed_lines.
        """
        import re as _re

        import flet as ft

        from src.core import ventas_db
        from src.core import ventas_db_config

        cfg = ventas_db.load_app_config()
        activas = {str(x).upper() for x in ventas_db.allowed_lines()}
        configuradas = [str(x).upper() for x in cfg.get("allowed_lines") or []]

        def _sufijo(cod: str) -> str:
            return cod[-2:].upper() if len(cod) >= 2 else cod.upper()

        # Entradas: (key, etiqueta, sufijo). Key única por checkbox.
        # Se cargan EN HILO: distinct_lineas() escanea el historial
        # (~1.28 GB, ~4s) y no debe bloquear el hilo UI al abrir el modal.
        entradas: list[tuple[str, str, str]] = []

        cajas: dict[str, tuple[ft.Checkbox, str]] = {}
        status = ft.Text("", size=12, color=G360Theme.text_muted_color())

        def actualizar_suma():
            n_sel = sum(1 for cb, _s in cajas.values() if cb.value)
            status.value = (
                f"{n_sel} de {len(cajas)} líneas marcadas\n\n"
                "⚠ CONTEXTO: Allowlist es para NC en sustentor.\n"
                "• Reportes de compras: SIEMPRE todo.\n"
                "• DB: espejo completo, sin filtros."
            )
            status.color = G360Theme.warning_color()
            page.update()

        # Lista en fila con wrap (2 columnas visuales) para el ancho del modal.
        # ft.Wrap no existe en Flet 0.28.x: el equivalente es Row(scroll=ft.ScrollMode.AUTO)
        # (mismo patrón que las chips de busqueda).
        li_cont = ft.Row(
            [
                ft.Column([], spacing=G360Theme.SPACE_XS, expand=True, scroll=ft.ScrollMode.AUTO),
                ft.Column([], spacing=G360Theme.SPACE_XS, expand=True, scroll=ft.ScrollMode.AUTO),
            ],
            spacing=G360Theme.SPACE_MD,
            height=340,
            expand=True,
        )
        li_cont.controls[0].controls.append(
            ft.Text("Cargando líneas…", size=12, color=G360Theme.text_muted_color())
        )

        def _crear_checkbox(key: str, etiqueta: str, sufijo: str, activa: bool):
            cb = control_factory.checkbox(etiqueta, value=activa, data=key)
            cb.on_change = lambda _, __=key: actualizar_suma()
            cajas[key] = (cb, sufijo)
            return cb

        def construir():
            cajas.clear()
            li_cont.controls[0].controls.clear()
            li_cont.controls[1].controls.clear()
            for key, etiqueta, sufijo in entradas:
                cb = _crear_checkbox(key, etiqueta, sufijo, sufijo in activas)
                col = (
                    li_cont.controls[0]
                    if len(li_cont.controls[0].controls) <= len(li_cont.controls[1].controls)
                    else li_cont.controls[1]
                )
                col.controls.append(cb)
            actualizar_suma()

        def _formar_entradas() -> None:
            """Reconstruye la lista desde la DB + extras manuales de config."""
            nonlocal entradas
            V = set()
            nuevas: list[tuple[str, str, str]] = []
            for lin in ventas_db.distinct_lineas():
                cod = str(lin["codigo"]).upper()
                nom = str(lin.get("nombre") or "").strip()
                etiqueta = f"{cod} · {nom}" if nom else cod
                nuevas.append((cod, etiqueta, _sufijo(cod)))
                V.add(cod)
                V.add(_sufijo(cod))
            if not nuevas:
                # Sin DB: lista base de 24 + extras manuales (comportamiento previo)
                base = list(ventas_db.DEFAULT_ALLOWED_LINES)
                nuevas = [(c, c, c) for c in base]
                V.update(base)
            # Extras manuales de config que no aparecen en la DB (ej. ZZ99)
            for cod in configuradas:
                if cod not in V:
                    nuevas.append((cod, f"{cod} (manual)", cod))
                    V.add(cod)
            entradas = nuevas
            construir()
            if page:
                page.update()

        import threading as _th

        def _cargar_async():
            def worker():
                try:
                    _formar_entradas()
                except Exception:
                    _logger.exception("carga de lineas en hilo fallo")
                    construir()
                    if page:
                        page.update()

            _th.Thread(target=worker, daemon=True).start()

        def guardar(_):
            if not entradas:
                status.value = "Aún cargando la lista de líneas… reintenta en un momento."
                status.color = self.app.G360_ACCENT
                page.update()
                return
            sel = sorted({_s for cb, _s in cajas.values() if cb.value})
            if not sel:
                status.value = "✗ Deja al menos una línea aprobada"
                status.color = self.app.G360_ERROR
                page.update()
                return
            cfg2 = ventas_db.load_app_config()
            cfg2["allowed_lines"] = sel
            cfg2["actividad_desde"] = f"{anio_dd.value or '2021'}-01-01"
            ventas_db.save_app_config(cfg2)
            activas.clear()
            activas.update(sel)
            piso_nuevo = ventas_db_config.set_actividad_anio(anio_dd.value)
            anio_nuevo = piso_nuevo[:4]
            # El allowlist queda horneado en agg_cliente_mes: sin rebuild el
            # fast-path del picker devolveria el allowlist viejo.
            ventas_db.rebuild_agg_async()
            es_default = (
                set(sel) == {str(x).upper() for x in ventas_db.DEFAULT_ALLOWED_LINES}
                and anio_nuevo == ventas_db_config.DEFAULT_ACTIVIDAD_DESDE[:4]
            )
            origen = "por defecto" if es_default else "personalizado"
            status.value = f"✓ Guardados {len(sel)} códigos + ventas desde {anio_nuevo} ({origen})"
            status.color = self.app.G360_SUCCESS
            page.update()
            _refrescar_preview(anio_nuevo)
            try:
                self._cargar_vendedores_dropdown()
            except Exception:
                pass

        def restaurar(_):
            cfg2 = ventas_db.load_app_config()
            cfg2.pop("allowed_lines", None)
            cfg2.pop("actividad_desde", None)
            ventas_db.save_app_config(cfg2)
            # Rebuild del agg: el allowlist por defecto tambien queda horneado.
            ventas_db.rebuild_agg_async()
            activas.clear()
            activas.update(str(x).upper() for x in ventas_db.allowed_lines())
            for _key, (cb, sufijo) in cajas.items():
                cb.value = sufijo in activas
            anio_dd.value = ventas_db_config.DEFAULT_ACTIVIDAD_DESDE[:4]
            status.value = (
                f"Restauradas las {len(ventas_db.allowed_lines())} líneas "
                f"y ventas desde 2021 (por defecto)"
            )
            status.color = self.app.G360_ACCENT
            actualizar_suma()
            _refrescar_preview(anio_dd.value)
            try:
                self._cargar_vendedores_dropdown()
            except Exception:
                pass

        def agregar(valor):
            cod = (valor or "").strip().upper()
            if not _re.fullmatch(r"[A-Z0-9]{2}", cod):
                status.value = f"«{(valor or '').strip()}» no es un código válido (ej. AD, 01, CA)"
                status.color = self.app.G360_ERROR
                page.update()
                return
            if cod in cajas:
                status.value = f"La línea {cod} ya está en la lista"
                status.color = self.app.G360_ACCENT
                page.update()
                return
            entradas.append((cod, f"{cod} (manual)", cod))
            _cb = _crear_checkbox(cod, f"{cod} (manual)", cod, True)
            _col = (
                li_cont.controls[0]
                if len(li_cont.controls[0].controls) <= len(li_cont.controls[1].controls)
                else li_cont.controls[1]
            )
            _col.controls.append(_cb)
            filtro.value = ""
            actualizar_suma()

        # Dropdown del piso de actividad: las ventas visibles arrancan desde
        # este año (el filtro se aplica en la query, no horneado).
        from datetime import date as _date

        _hoy = _date.today().year
        anio_dd = control_factory.dropdown(
            "Ventas visibles desde",
            width=control_factory.WIDTH_FILTER,
            value=str(ventas_db_config.actividad_anio()),
        )
        anio_dd.options = [ft.dropdown.Option(str(a)) for a in range(2000, _hoy + 1)]

        preview = ft.Text("", size=G360Theme.TYPE_BODY, color=G360Theme.text_muted_color())

        def _refrescar_preview(anio_str):
            """Preview de filas/clientes visibles desde el año elegido (en hilo)."""
            import threading as _th2

            def worker():
                try:
                    piso = f"{(str(anio_str) or '2021')[:4]}-01-01"
                    conn = ventas_db.connect(readonly=True)
                    try:
                        row = conn.execute(
                            "SELECT COUNT(*), COUNT(DISTINCT id_cliente) FROM ventas "
                            "WHERE fecha_orig >= ? AND "
                            + ventas_db_config.active_line_sql("id_linea"),
                            (piso,),
                        ).fetchone()
                    finally:
                        conn.close()
                    preview.value = (
                        f"Desde {piso[:4]}: {row[0]:,} filas · {row[1]:,} clientes visibles"
                    )
                    preview.color = G360Theme.text_muted_color()
                    if page:
                        page.update()
                except Exception:
                    _logger.exception("preview allowlist fallo")

            _th2.Thread(target=worker, daemon=True).start()

        filtro = control_factory.text_field(
            "Filtrar / agregar código de línea",
            width=control_factory.WIDTH_FILTER,
            on_submit=lambda e: agregar(e.control.value),
            on_change=lambda e: filtrar_live(e.control.value),
        )

        def filtrar_live(texto):
            t = (texto or "").strip().upper()
            for _key, (cb, _s) in cajas.items():
                etiqueta = str(cb.label or "").upper()
                cb.visible = (not t) or (t in etiqueta)
            page.update()

        def adoptar_del_cartucho(_e):
            """Trae el allowlist del cartucho y lo deja marcado aca mismo.

            Vive en ESTA pestana y en ningun otro lado: es donde el usuario
            ve y edita sus lineas, asi que es donde tiene que estar la opcion
            de adoptar las ajenas. Lee solo el manifiesto (no importa la DB)
            y, al confirmar, refresca los checks para que se vea aplicado.
            """
            import threading as _th3
            from pathlib import Path as _Path

            from src.core.cartucho import adoptar_lineas, leer_allowlist_cartucho

            def pick():
                ruta = None
                try:
                    ruta = self.app._pick_file(
                        "Elegir CARTUCHO.json para ver sus líneas", allowed_extensions=["json"]
                    )
                except Exception:
                    pass
                if not ruta:
                    return
                try:
                    nuevas = leer_allowlist_cartucho(_Path(ruta))
                except Exception as ex:
                    status.value = f"✗ No se pudo leer: {ex}"
                    status.color = self.app.G360_ERROR
                    _safe_update(page)
                    return
                if not nuevas:
                    status.value = "Ese cartucho no trae líneas."
                    status.color = self.app.G360_WARNING
                    _safe_update(page)
                    return
                actuales = set(ventas_db.allowed_lines())
                otras = sorted(set(nuevas) - actuales)
                if not otras:
                    status.value = "Ya trabajás con esas líneas."
                    status.color = self.app.G360_SUCCESS
                    _safe_update(page)
                    return
                status.value = (
                    f"El cartucho trae {len(nuevas)} líneas "
                    f"({len(otras)} nuevas para vos: {', '.join(otras[:12])}"
                    f"{'…' if len(otras) > 12 else ''}). "
                    "Confirma abajo para adoptarlas."
                )
                status.color = self.app.G360_WARNING
                _safe_update(page)

                def confirmar(_ev):
                    page.pop_dialog()
                    try:
                        r = adoptar_lineas(nuevas)
                        status.value = (
                            f"✓ Líneas adoptadas: {len(r['despues'])} "
                            f"(antes {len(r['antes'])}). Rige al instante."
                        )
                        status.color = self.app.G360_SUCCESS
                        # Refrescar los checks: el allowlist cambio y la
                        # lista visible tiene que mostrarlo sin reabrir.
                        try:
                            activas.clear()
                            activas.update(str(x).upper() for x in ventas_db.allowed_lines())
                            construir()
                        except Exception:
                            pass
                    except Exception as ex:
                        status.value = f"✗ No se pudo adoptar: {ex}"
                        status.color = self.app.G360_ERROR
                    _safe_update(page)

                dlg_lineas = ft.AlertDialog(
                    modal=True,
                    title=ft.Text("Adoptar líneas del cartucho"),
                    content=ft.Text(
                        f"Tu configuración actual ({len(actuales)}) se reemplaza "
                        f"por la del cartucho ({len(nuevas)}). Solo cambia qué "
                        f"líneas ves; la DB no se toca."
                    ),
                    actions=[
                        ft.TextButton(ft.Text("Cancelar"), on_click=lambda _: page.pop_dialog()),
                        ft.TextButton(ft.Text("Adoptar"), on_click=confirmar),
                    ],
                )
                page.show_dialog(dlg_lineas)

            _th3.Thread(target=pick, daemon=True).start()

        row_btns = ft.Row(
            [
                ft.FilledButton(
                    ft.Text("💾 Guardar"),
                    height=34,
                    on_click=guardar,
                    style=ft.ButtonStyle(bgcolor=self.app.G360_ACCENT),
                ),
                ft.TextButton(ft.Text("Restaurar por defecto"), on_click=restaurar),
                ft.OutlinedButton(
                    ft.Text("Adoptar del cartucho"),
                    height=34,
                    icon=ft.Icons.CHECKLIST_OUTLINED,
                    on_click=adoptar_del_cartucho,
                    tooltip="Trae las líneas de un cartucho y las deja marcadas acá",
                ),
            ],
            spacing=G360Theme.SPACE_SM,
        )

        _cargar_async()  # puebla la lista en hilo (spinner hasta que llegue)
        cuerpo = ft.Column(
            [
                G360Theme.section_header(ft.Icons.CATEGORY_OUTLINED, "LÍNEAS DE PRODUCTO ACTIVAS"),
                ft.Text(
                    "Todas las líneas de tu DB local. Marca las aprobadas para "
                    "la captura de intranet (se guardan sus códigos de 2 letras). "
                    "También puedes escribir un código nuevo y dar Enter.",
                    size=G360Theme.TYPE_BODY,
                    color=G360Theme.text_muted_color(),
                ),
                ft.Row([filtro, anio_dd], alignment=ft.MainAxisAlignment.CENTER),
                li_cont,
                row_btns,
                preview,
                status,
            ],
            spacing=G360Theme.SPACE_SM,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
        )
        _refrescar_preview(ventas_db_config.actividad_anio())
        return cuerpo

    def _panel_campos(self, page):
        """Pestaña Campos: cobertura e índice de cada campo crítico + O/C pendientes.

        Red de seguridad anti-O/C: un campo que una captura deja de traer
        no avisa (el filtro devuelve 0 filas y se lee como "no hay datos").
        Acá se ve cobertura, índice y veredicto por campo, el botón
        "Contrastar con origen" (últimos 90 días) y las O/C en colisión
        con sus botones de resolución. Todo lo pesado va en hilos: el
        auditor son ~6 escaneos en frío.
        """
        import threading
        from datetime import date

        import flet as ft

        from src.core import ventas_db

        COL_VER = {
            "ok": G360Theme.success_color(),
            "sin_indice": G360Theme.warning_color(),
            "degradado": self.app.G360_WARNING,
            "perdido": G360Theme.error_color(),
        }

        status = ft.Text("Auditando campos…", size=12, color=G360Theme.text_muted_color())
        tabla = ft.Column(spacing=2, scroll=ft.ScrollMode.AUTO, height=180)
        contraste_out = ft.Column(spacing=2, scroll=ft.ScrollMode.AUTO, height=100)
        oc_list = ft.Column(spacing=G360Theme.SPACE_XS, scroll=ft.ScrollMode.AUTO, height=110)

        def _upd():
            try:
                if page:
                    page.update()
            except Exception:
                pass

        def _pintar_campos(filas):
            tabla.controls.clear()
            tabla.controls.append(
                ft.Row(
                    [
                        ft.Text("Campo", size=10, weight=ft.FontWeight.W_600, width=150),
                        ft.Text("Cobertura", size=10, weight=ft.FontWeight.W_600, width=80),
                        ft.Text("Índice", size=10, weight=ft.FontWeight.W_600, width=150),
                        ft.Text("Estado", size=10, weight=ft.FontWeight.W_600, expand=True),
                    ],
                    spacing=6,
                )
            )
            peor = "ok"
            for r in filas:
                v = r["veredicto"]
                if v == "perdido" or (peor == "ok" and v != "ok"):
                    peor = v
                elif peor == "sin_indice" and v == "degradado":
                    peor = v
                tabla.controls.append(
                    ft.Row(
                        [
                            ft.Text(r["etiqueta"], size=12, width=150),
                            ft.Text(f"{100.0 * r['cobertura']:.1f}%", size=12, width=80),
                            ft.Text(
                                "✓ " + r["indice"] if r["tiene_indice"] else "✗ " + r["indice"],
                                size=10,
                                width=150,
                                color=(
                                    G360Theme.success_color()
                                    if r["tiene_indice"]
                                    else G360Theme.warning_color()
                                ),
                            ),
                            ft.Text(
                                v.upper(),
                                size=12,
                                weight=ft.FontWeight.W_600,
                                color=COL_VER.get(v),
                                expand=True,
                            ),
                        ],
                        spacing=6,
                    )
                )
            n_mal = sum(1 for r in filas if r["veredicto"] != "ok")
            status.value = (
                f"{len(filas) - n_mal} de {len(filas)} campos ok"
                if not n_mal
                else f"{n_mal} campo(s) requieren atención (ver Estado)"
            )
            status.color = COL_VER.get(peor, G360Theme.text_muted_color())
            _upd()

        def worker_campos():
            try:
                conn = ventas_db.connect(readonly=True)
                try:
                    filas = ventas_db.auditar_campos_criticos(conn)
                finally:
                    conn.close()
                _pintar_campos(filas)
            except Exception as ex:
                status.value = f"auditoría falló: {ex}"
                status.color = G360Theme.error_color()
                _upd()

        def _pintar_ocs(pends):
            oc_list.controls.clear()
            if not pends:
                oc_list.controls.append(
                    ft.Text("Sin O/C en colisión.", size=12, color=G360Theme.success_color())
                )
            for p in pends:
                cid, norm = p["id_cliente"], p["norm"]
                oc_list.controls.append(
                    ft.Row(
                        [
                            ft.Text(f"{cid} · {norm} ({p['filas']} filas)", size=12, expand=True),
                            ft.TextButton(
                                ft.Text("Confirmar"),
                                on_click=lambda _, c=cid, n=norm: _resolver(c, n, "confirmado"),
                            ),
                            ft.TextButton(
                                ft.Text("Separar"),
                                on_click=lambda _, c=cid, n=norm: _resolver(c, n, "separado"),
                            ),
                        ],
                        spacing=G360Theme.SPACE_XS,
                    )
                )
            _upd()

        def _recargar_ocs():
            try:
                conn = ventas_db.connect(readonly=True)
                est = ventas_db.connect_estado(readonly=True)
                try:
                    pends = ventas_db.ocs_pendientes(conn, est)
                finally:
                    est.close()
                    conn.close()
                _pintar_ocs(pends)
            except Exception as ex:
                oc_list.controls.clear()
                oc_list.controls.append(
                    ft.Text(
                        f"O/C pendientes no disponibles: {ex}",
                        size=12,
                        color=G360Theme.error_color(),
                    )
                )
                _upd()

        def _resolver(cid, norm, accion):
            def _run():
                try:
                    conn = ventas_db.connect(readonly=False)
                    est = ventas_db.connect_estado(readonly=False)
                    try:
                        n = ventas_db.oc_resolver(conn, cid, norm, accion, est)
                    finally:
                        est.close()
                        conn.close()
                    self.app.show_snackbar(
                        f"O/C {norm} ({cid}): {accion}, {n} filas", self.app.G360_SUCCESS
                    )
                    _recargar_ocs()
                except Exception as ex:
                    from src.ui.mensajes import mensaje

                    self.app.show_snackbar(mensaje(ex, "resolver el cliente"), self.app.G360_ERROR)

            threading.Thread(target=_run, daemon=True).start()

        def _contrastar(_):
            contraste_out.controls.clear()
            contraste_out.controls.append(
                ft.Text(
                    "Contrastando últimos 90 días…", size=12, color=G360Theme.text_muted_color()
                )
            )
            _upd()

            def _run():
                try:
                    from src.core.db_network import contrastar_con_origen

                    hasta = date.today().isoformat()
                    desde = (date.today() - timedelta(days=89)).isoformat()
                    rep = contrastar_con_origen(desde, hasta)
                    contraste_out.controls.clear()
                    if not rep.get("origen"):
                        contraste_out.controls.append(
                            ft.Text(
                                "Sin DB fuente visible: no se pudo contrastar.",
                                size=12,
                                color=G360Theme.warning_color(),
                            )
                        )
                    else:
                        f = rep["filas"]
                        contraste_out.controls.append(
                            ft.Text(
                                f"Origen {rep['origen']}: local {f['local']:,} vs "
                                f"origen {f['origen']:,} filas · "
                                f"solo-local {rep['folios_solo_local']:,} · "
                                f"solo-origen {rep['folios_solo_origen']:,}",
                                size=12,
                                color=G360Theme.text_muted_color(),
                            )
                        )
                        for c, v in rep["columnas"].items():
                            pierde = v.get("pierde")
                            contraste_out.controls.append(
                                ft.Row(
                                    [
                                        ft.Text(c, size=12, width=150),
                                        ft.Text(
                                            f"local {v['local']:,} / origen {v['origen']:,}",
                                            size=12,
                                            expand=True,
                                        ),
                                        ft.Text(
                                            "PIERDE" if pierde else "ok",
                                            size=12,
                                            weight=ft.FontWeight.W_600,
                                            color=(
                                                G360Theme.error_color()
                                                if pierde
                                                else G360Theme.success_color()
                                            ),
                                        ),
                                    ],
                                    spacing=6,
                                )
                            )
                    _upd()
                except Exception as ex:
                    contraste_out.controls.clear()
                    contraste_out.controls.append(
                        ft.Text(f"contraste falló: {ex}", size=12, color=G360Theme.error_color())
                    )
                    _upd()

            threading.Thread(target=_run, daemon=True).start()

        btn_contraste_archivo = ft.TextButton(
            ft.Text("Desde archivo (DB fuente)"),
            on_click=_contrastar,
            tooltip="Compara cobertura por columna contra la DB del productor en disco/red.",
        )

        threading.Thread(target=worker_campos, daemon=True).start()
        threading.Thread(target=_recargar_ocs, daemon=True).start()

        return ft.Column(
            [
                ft.Text("Campos críticos del sustentor", size=12, weight=ft.FontWeight.W_600),
                status,
                tabla,
                ft.Divider(height=8),
                ft.Row(
                    [btn_contraste_archivo],
                    alignment=ft.MainAxisAlignment.CENTER,
                    spacing=G360Theme.SPACE_SM,
                ),
                contraste_out,
                ft.Divider(height=8),
                ft.Text(
                    "O/C en colisión (pendientes de revisión)", size=12, weight=ft.FontWeight.W_600
                ),
                oc_list,
            ],
            spacing=6,
            scroll=ft.ScrollMode.AUTO,
        )

    def _panel_gestion(self, page):
        """Pestaña 'Gestión': importar/exportar cartucho y ver estado de la DB."""
        import threading
        from pathlib import Path

        import flet as ft

        from src.core import ventas_db
        from src.core.db_network import get_db_info_quick

        def elegir_cartucho(_):
            def pick():
                ruta = None
                try:
                    ruta = self.app._pick_file(
                        "Elegir cartucho (.zip), CARTUCHO.json o historial.db",
                        allowed_extensions=["zip", "json", "db", "sqlite"],
                    )
                except Exception:
                    pass
                if not ruta:
                    return
                p = Path(ruta)
                # .zip va directo; CARTUCHO.json -> su carpeta;
                # historial.db suelto -> semilla al vuelo.
                if p.suffix.lower() == ".db":
                    # Semilla directa: no hay manifiesto que leer, importar directo.
                    _importar_cartucho(p)
                    return
                objetivo = p if p.suffix.lower() == ".zip" else p.parent
                # Confirmar ANTES de lo pesado: leer el manifiesto es
                # instantaneo (no extrae los GB), y el modo se decide de ahi.
                # Sin esto, el usuario espera minutos en silencio y recien al
                # final se entera si fue reemplazo o merge.
                try:
                    from src.core.cartucho import previsualizar_cartucho

                    prev = previsualizar_cartucho(objetivo)
                except Exception as ex:
                    status.value = f"✗ No se pudo leer el manifiesto: {ex}"
                    status.color = self.app.G360_ERROR
                    _safe_update(page)
                    return

                def _confirmar(_e, forzar=""):
                    try:
                        page.pop_dialog()
                    except Exception:
                        pass
                    _importar_cartucho(objetivo, forzar=forzar)

                modo = prev.get("modo", "?")
                filas = prev.get("ventas_filas", 0)
                fmin, fmax = prev.get("fecha_min"), prev.get("fecha_max")
                rango_txt = f"{fmin} → {fmax}" if fmin or fmax else "?"
                if modo == "reemplazar":
                    que = (
                        "REEMPLAZA tu historial actual. "
                        "Se hace backup antes, pero revisa que sea lo que queres."
                    )
                    color_modo = self.app.G360_WARNING
                else:
                    que = "Se SUMA a tu historial (no borra nada)."
                    color_modo = self.app.G360_SUCCESS
                tam = f" · {prev['zip_mb']} MB" if prev.get("zip_mb") else ""
                # Frescura de la copia: antes de reemplazar o mergear hay que
                # saber de cuándo son los datos (un completo viejo pisa lo
                # nuevo; un incremental viejo suma poco). Sin generado_en
                # (cartuchos viejos) no se muestra la línea.
                fresca = ""
                try:
                    from src.core.fechas import fecha_hora_ui as _fhu

                    _gen = prev.get("generado_en")
                    if _gen:
                        _txt = f"Generado {_fhu(_gen, _gen)}"
                        if prev.get("frescura"):
                            _txt += f" ({prev['frescura']})"
                        if prev.get("generado_por"):
                            _txt += f" por {prev['generado_por']}"
                        fresca = _txt
                except Exception:
                    fresca = ""

                # Botones: "Importar" es el camino canonico (auto-detect).
                # "Forzar reemplazo" aplica el cartucho como si fuera completo,
                # ignorando la logica de merge (para when el usuario sabe que
                # el cartucho es la version oficial).
                # "Vaciar y cargar nuevo" borra la DB local antes de importar
                # (solo cuando ya existe una DB; caso contrario es identico a
                # reemplazar).
                has_db = ventas_db.db_path().exists()
                accion_importar = ft.FilledButton(
                    ft.Text("Importar"), on_click=lambda _: _confirmar(None, "")
                )
                acciones = [
                    ft.TextButton(ft.Text("Cancelar"), on_click=lambda _: page.pop_dialog()),
                    accion_importar,
                ]
                # Forzar reemplazo siempre visible cuando el modo detectado
                # no es reemplazar (el usuario quiere insistir).
                if modo != "reemplazar":
                    acciones.insert(
                        1,
                        ft.TextButton(
                            ft.Text("Forzar reemplazo"),
                            style=ft.ButtonStyle(
                                bgcolor=G360Theme.with_opacity(0.15, self.app.G360_ACCENT),
                                color=self.app.G360_ACCENT,
                            ),
                            on_click=lambda _: _confirmar(None, "reemplazar"),
                        ),
                    )

                # "Vaciar y cargar nuevo": segundo dialogo de confirmacion.
                def _abrir_vaciar(_):
                    try:
                        page.pop_dialog()
                    except Exception:
                        pass

                    dlg_vaciar = ft.AlertDialog(
                        modal=True,
                        title=ft.Text(
                            "⚠ Vaciar y cargar nuevo",
                            size=14,
                            weight=ft.FontWeight.BOLD,
                            color=self.app.G360_ERROR,
                        ),
                        content=ft.Column(
                            [
                                ft.Text(
                                    "Se BORRARÁ la base actual y se importará "
                                    "el cartucho desde cero. No hay forma de "
                                    "deshacer (excepto el backup diario).",
                                    size=12,
                                ),
                                ft.Text(
                                    f"Local: {filas:,} filas en el cartucho ({rango_txt}).{tam}",
                                    size=12,
                                    color=G360Theme.text_muted_color(),
                                ),
                            ],
                            spacing=G360Theme.SPACE_SM,
                            tight=True,
                        ),
                        actions=[
                            ft.TextButton(
                                ft.Text("Cancelar"),
                                on_click=lambda _: page.pop_dialog(),
                            ),
                            ft.FilledButton(
                                ft.Text("Vaciar y cargar"),
                                style=ft.ButtonStyle(
                                    bgcolor=self.app.G360_ERROR,
                                ),
                                on_click=lambda _: _confirmar(None, "reemplazar"),
                            ),
                        ],
                        actions_alignment=ft.MainAxisAlignment.END,
                    )
                    try:
                        page.show_dialog(dlg_vaciar)
                        page.update()
                    except Exception:
                        _importar_cartucho(objetivo, forzar="reemplazar")

                if has_db:
                    acciones.insert(
                        1,
                        ft.TextButton(
                            ft.Text("Vaciar y cargar"),
                            style=ft.ButtonStyle(
                                color=self.app.G360_ERROR,
                            ),
                            on_click=_abrir_vaciar,
                        ),
                    )

                dlg_conf = ft.AlertDialog(
                    modal=True,
                    title=ft.Text("Importar cartucho", size=14, weight=ft.FontWeight.BOLD),
                    content=ft.Column(
                        [
                            ft.Text(
                                f"{filas:,} filas ({rango_txt}){tam}",
                                size=13,
                                weight=ft.FontWeight.W_600,
                            ),
                            *(
                                [
                                    ft.Text(
                                        fresca,
                                        size=12,
                                        color=G360Theme.text_muted_color(),
                                    )
                                ]
                                if fresca
                                else []
                            ),
                            ft.Text(que, size=12, color=color_modo),
                        ],
                        spacing=G360Theme.SPACE_SM,
                        tight=True,
                    ),
                    actions=acciones,
                    actions_alignment=ft.MainAxisAlignment.END,
                )
                try:
                    page.show_dialog(dlg_conf)
                    page.update()
                except Exception:
                    # Si el dialogo no abre, no se bloquea: sigue directo.
                    _importar_cartucho(objetivo)

            threading.Thread(target=pick, daemon=True).start()

        def _exportar_cartucho(_):
            from src.core.cartucho import exportar_cartucho

            def _correr(desde=None, hasta=None):
                return _correr_export_cartucho(
                    carpeta_export=ventas_db.data_dir() / "export",
                    status=status,
                    btn_export=btn_export,
                    app=self.app,
                    page=page,
                    exportar=exportar_cartucho,
                    desde=desde,
                    hasta=hasta,
                )

            def _abrir_dialogo(_e):
                # Completo vs incremental NO son equivalentes: el completo
                # reemplaza, el incremental solo MERGEA sobre lo que el
                # cliente ya tiene. Confundirlos deja al cliente thinking que
                # tiene el historico entero cuando tiene una parte.
                import flet as _ft
                from src.ui.widgets import control_factory as _cf

                opc = _ft.Dropdown(
                    label="Que cartucho",
                    width=320,
                    value="inc",
                    # text Y content: sin text, el dropdown cerrado muestra
                    # la key ("inc") en vez del rotulo.
                    options=[
                        _ft.dropdown.Option(
                            key="inc",
                            text="Incremental (se suma al del cliente)",
                            content="Incremental (se suma al del cliente)",
                        ),
                        _ft.dropdown.Option(
                            key="full",
                            text="Completo (reemplaza todo)",
                            content="Completo (reemplaza todo)",
                        ),
                    ],
                    dense=True,
                    text_size=control_factory.TEXT_SIZE,  # 14: coincide con control_factory.text_size
                    content_padding=control_factory.CONTENT_PADDING,  # 12/8: coincide con CONTENT_PADDING de control_factory
                    border=ft.OutlineInputBorder(  # igual que control_factory.BORDER_INPUT
                        border_radius=control_factory.RADIUS,  # 12: coincide con RADIUS de control_factory
                        side=ft.BorderSide(1, G360Theme.border_subtle_color()),
                    ),
                    bgcolor=control_factory.COLOR_INPUT,  # tono hundido, igual que los demas inputs
                    color=G360Theme.text_primary_color(),  # texto legible sobre el fondo hundido
                )
                fecha = _cf.text_field(
                    "Desde (AAAA-MM-DD)",
                    width=200,
                    hint="Solo para incremental",
                )

                # Atajos para el caso comun (del 01 a hoy): evitan tipear la
                # fecha y el formato equivocado, que es el error mas comun.
                def _poner_desde(_e, valor: str):
                    fecha.value = valor
                    # El update del control a veces no repinta dentro del
                    # dialogo recien abierto; el page.update() lo fuerza. Sin
                    # esto, el clic "parece no hacer nada" aunque el valor
                    # quede seteado (el modal "no se actualiza").
                    for _upd_fn in (fecha.update, page.update):
                        try:
                            _upd_fn()
                            break
                        except Exception:
                            continue

                def _primer_dia_mes() -> str:
                    from datetime import date as _date

                    return _date.today().replace(day=1).isoformat()

                def _hace_30() -> str:
                    from datetime import date as _date
                    from datetime import timedelta as _td

                    return (_date.today() - _td(days=30)).isoformat()

                atajos = _ft.Row(
                    [
                        _ft.TextButton(
                            ft.Text("Desde el 01"),
                            tooltip="Primer dia del mes actual",
                            on_click=lambda _: _poner_desde(None, _primer_dia_mes()),
                        ),
                        _ft.TextButton(
                            ft.Text("Ultimos 30 dias"),
                            tooltip="Hoy menos 30 dias",
                            on_click=lambda _: _poner_desde(None, _hace_30()),
                        ),
                    ],
                    spacing=G360Theme.SPACE_XS,
                )
                info = _ft.Text(
                    "El incremental solo trae las ventas desde esa fecha y se "
                    "suma a lo que el cliente ya tiene. El completo trae todo "
                    "y reemplaza su historial.",
                    size=11,
                    color=G360Theme.text_muted_color(),
                )

                def _toggle(_e):
                    fecha.disabled = opc.value != "inc"
                    try:
                        fecha.update()
                    except Exception:
                        pass

                opc.on_change = _toggle
                _toggle(None)

                def _ok(_e):
                    if opc.value == "full":
                        page.pop_dialog()
                        _correr()
                        return
                    # El campo es libre (ej. 2026-08-01) y carga hasta hoy.
                    err = validar_fecha_desde(fecha.value)
                    if err:
                        self.app.show_snackbar(err, self.app.G360_WARNING)
                        return
                    d = (fecha.value or "").strip()
                    page.pop_dialog()
                    _correr(desde=d)

                dlg = _ft.AlertDialog(
                    modal=True,
                    title=_ft.Text("Exportar cartucho", size=14, weight=_ft.FontWeight.BOLD),
                    content=_ft.Column(
                        [opc, fecha, atajos, info], spacing=G360Theme.SPACE_SM, tight=True, width=340
                    ),
                    actions=[
                        _ft.TextButton(ft.Text("Cancelar"), on_click=lambda _: page.pop_dialog()),
                        _ft.FilledButton(ft.Text("Exportar"), on_click=_ok),
                    ],
                    actions_alignment=_ft.MainAxisAlignment.END,
                )
                page.show_dialog(dlg)

            # El boton pide el modo antes de exportar: una exportacion es
            # lenta y重型, y equivocarse de modo deja al cliente con una DB
            # que no es la que cree.
            btn_export.on_click = _abrir_dialogo
            _abrir_dialogo(None)

        def _abrir_export(_):
            try:
                import os as _os

                export_dir = ventas_db.data_dir() / "export"
                export_dir.mkdir(parents=True, exist_ok=True)

                _os.startfile(  # noqa: S606 - solo Windows
                    str(export_dir)
                )
                archivos = [p for p in export_dir.iterdir() if p.is_file()]
                if not archivos:
                    status.value = 'Carpeta export creada. Todavía no hay cartuchos exportados.'
                    status.color = self.app.G360_WARNING
                else:
                    status.value = "Carpeta export abierta en el explorador"
                    status.color = self.app.G360_SUCCESS
            except Exception as ex:
                status.value = f"? No se pudo abrir: {ex}"
                status.color = self.app.G360_ERROR

        def _importar_cartucho(carpeta: Path, forzar: str = ""):
            # Wrapper thin: el cuerpo real vive en _importar_cartucho_accion
            # (método de clase) para poder reutilizarlo desde el modal de
            # primera carga sin duplicar la lógica del import ni el snackbar.
            self._importar_cartucho_accion(page, status, carpeta, forzar=forzar)

        db_info_text = ft.Text(
            "Cargando...", size=G360Theme.TYPE_BODY, color=G360Theme.text_muted_color()
        )
        status = ft.Text("", size=12, color=G360Theme.text_muted_color())

        def _load_db_info():
            try:
                info = (
                    get_db_info_quick(ventas_db.db_path()) if ventas_db.db_path().exists() else {}
                )
                if info.get("exists"):
                    db_info_text.value = (
                        f"DB actual: {info.get('rows', 0):,} filas | "
                        f"{info.get('size_mb', 0):.0f} MB | "
                        f"ultima fecha: {info.get('fecha_max', '?')}"
                    )
                else:
                    db_info_text.value = "No hay DB local."
                _safe_update(page)
            except Exception:
                pass

        threading.Thread(target=_load_db_info, daemon=True).start()

        cuerpo = ft.Column(
            [
                ft.Container(
                    content=ft.Column(
                        [
                            G360Theme.section_header(ft.Icons.STORAGE_OUTLINED, "DB ACTUAL"),
                            db_info_text,
                        ],
                        spacing=G360Theme.SPACE_XS,
                        tight=True,
                    ),
                    bgcolor=G360Theme.surface_variant_color(),
                    border_radius=G360Theme.RADIUS_CONTROL,
                    padding=ft.Padding.symmetric(horizontal=G360Theme.SPACE_MD, vertical=10),
                    border=ft.Border.all(1, G360Theme.border_subtle_color()),
                ),
                ft.Container(height=4),
                ft.Container(
                    content=ft.Column(
                        [
                            G360Theme.section_header(ft.Icons.INVENTORY_2_OUTLINED, "CARTUCHO"),
                            ft.Container(height=4),
                            ft.Text(
                                "Importa desde el productor Tauri (ventas-db): "
                                "elige el .zip o el CARTUCHO.json. Se valida el manifiesto, "
                                "reemplaza si es más nuevo o trae lo que falta sin pisar nada.",
                                size=G360Theme.TYPE_BODY,
                                color=G360Theme.text_muted_color(),
                            ),
                            ft.Container(height=6),
                            ft.FilledButton(
                                ft.Text("Importar cartucho..."),
                                height=G360Theme.BTN_HEIGHT_SM,
                                icon=ft.Icons.DOWNLOAD_OUTLINED,
                                on_click=elegir_cartucho,
                                style=ft.ButtonStyle(
                                    bgcolor=G360Theme.with_opacity(0.15, self.app.G360_ACCENT),
                                    color=self.app.G360_ACCENT,
                                ),
                            ),
                            ft.Text(
                                "Para llevar a otra PC: genera el .zip único "
                                "(DB + sidecar + manifiesto).",
                                size=G360Theme.TYPE_BODY,
                                color=G360Theme.text_muted_color(),
                            ),
                            ft.Container(height=6),
                            ft.Row(
                                [
                                    btn_export := ft.FilledButton(
                                        ft.Text("📦 Exportar cartucho"),
                                        height=G360Theme.BTN_HEIGHT_SM,
                                        icon=ft.Icons.UPLOAD_OUTLINED,
                                        on_click=_exportar_cartucho,
                                        style=ft.ButtonStyle(
                                            bgcolor=self.app.G360_ACCENT,
                                        ),
                                    ),
                                    ft.OutlinedButton(
                                        ft.Text("📂 Abrir export"),
                                        height=G360Theme.BTN_HEIGHT_SM,
                                        on_click=_abrir_export,
                                    ),
                                ],
                                spacing=G360Theme.SPACE_SM,
                            ),
                            ft.Container(height=6),
                            status,
                        ],
                        spacing=0,
                        tight=True,
                    ),
                    bgcolor=G360Theme.surface_variant_color(),
                    border_radius=G360Theme.RADIUS_CONTROL,
                    padding=ft.Padding.symmetric(horizontal=G360Theme.SPACE_MD, vertical=10),
                    border=ft.Border.all(1, G360Theme.border_subtle_color()),
                ),
                ft.Container(height=8),
                # ── Modo avanzado: captura XLS por intranet ──
                # Fallback para casos donde «Actualizar hoy» no alcanza
                # (ej. app cerrada varios meses). Para el día a día usar «Actualizar hoy».
                ft.Row(
                    [
                        ft.TextButton(
                            ft.Text("Modo avanzado (captura XLS por intranet)"),
                            icon=ft.Icons.MORE_HORIZ,
                            style=ft.ButtonStyle(color=G360Theme.text_muted_color()),
                            on_click=self._gestionar_datos,
                            tooltip=(
                                "Descargas lentas por intranet (formato XLS). "
                                "Para el día a día usa «Actualizar hoy»."
                            ),
                        ),
                    ],
                    alignment=ft.MainAxisAlignment.CENTER,
                ),
            ],
            spacing=6,
            tight=True,
            scroll=ft.ScrollMode.AUTO,
        )
        return cuerpo

    def _construir_strip_captura(self) -> ft.Container:
        """Tira de estado del proceso de captura en segundo plano (estilo Tauri:
        paso a paso visible aunque se cierre el dialog). Polling de CAPTURE_STATUS.

        Layout compacto de dos líneas:
          Linea 1: fase + progreso principal (chunks, actual, filas, tiempo, ETA)
          Linea 2: historial resumido (ultimos OK + fallidos)
        """
        import flet as ft

        self.strip_txt = ft.Text("", size=12, expand=True, weight=ft.FontWeight.W_500)
        self.strip_hist = ft.Text("", size=11, color=G360Theme.text_muted_color(), max_lines=1)
        self.strip_bar = ft.ProgressBar(value=0, visible=False, expand=True, height=4)
        self.btn_strip_stop = ft.TextButton(
            ft.Text("Detener"),
            visible=False,
            on_click=self._strip_stop,
            tooltip="Aborta la captura al instante (cierra el socket HTTP en vuelo)",
        )
        self.strip_captura = ft.Container(
            content=ft.Column(
                [
                    ft.Row(
                        [self.strip_txt, self.btn_strip_stop],
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        spacing=G360Theme.SPACE_SM,
                    ),
                    self.strip_bar,
                    self.strip_hist,
                ],
                spacing=2,
            ),
            padding=ft.Padding.symmetric(horizontal=10, vertical=6),
            border_radius=G360Theme.RADIUS_CONTROL,
            bgcolor=G360Theme.accent_soft_color(0.08),
            visible=False,
        )
        self._refrescar_strip()
        return self.strip_captura

    def _refrescar_strip(self):
        """Sincroniza la tira con CAPTURE_STATUS (llamado por el poll cada 1s)."""
        try:
            from src.core.capture_service import CAPTURE_STATUS

            snap = CAPTURE_STATUS.snapshot()
            strip = self.strip_captura
            if strip is None or self.app.page is None:
                return
            import time as _t

            def _fmt(s: float) -> str:
                s = int(max(0, s))
                if s < 60:
                    return f"{s}s"
                m, ss = divmod(s, 60)
                if m < 60:
                    return f"{m}m {ss:02d}s"
                h, m = divmod(m, 60)
                return f"{h}h {m:02d}m"

            def _fmt_pct(pct: float) -> str:
                return f"{pct * 100:.0f}%"

            if snap["running"]:
                elapsed = _t.time() - snap["started_at"] if snap["started_at"] else 0
                total = snap["display_total"]
                index = snap["index"]
                eta = ""
                if snap["pct"] > 0.02:
                    eta = f" · ETA {_fmt(elapsed / snap['pct'] * (1 - snap['pct']))}"
                current = f" · {snap['current']}" if snap["current"] else ""
                self.strip_txt.value = (
                    f"⬇ {snap['phase_text']} | {snap['mode'] or 'Descarga'}"
                    f" · {index}/{total} chunks{current}"
                    f" · {snap['filas']:,} filas · {_fmt(elapsed)}{eta}"
                )
                # Linea 2: historial compacto — ultimos 6 OK + fallidos
                ult_ok = [f"✓{l}" for l in snap["ok"][-6:]]
                fall_text = f" ✗{len(snap['fallidos'])}" if snap["fallidos"] else ""
                self.strip_hist.value = (" ".join(ult_ok) + fall_text).strip() or snap.get(
                    "message", ""
                )[:100]
                self.strip_bar.visible = True
                self.strip_bar.value = snap["pct"] if snap["pct"] > 0 else None
                self.btn_strip_stop.visible = True
                strip.visible = True
            elif snap["finished_at"] and _t.time() - snap["finished_at"] < 120:
                estado = (
                    "detenida"
                    if snap["abortado"]
                    else ("con fallos" if snap["fallidos"] else "completada")
                )
                self.strip_txt.value = (
                    f"{'⏹' if snap['abortado'] else '✓'} Descarga {estado}"
                    f" · {snap['filas']:,} filas"
                    + (f" · ✗ {len(snap['fallidos'])} fallidos" if snap["fallidos"] else "")
                )
                ult_ok = [f"✓{l}" for l in snap["ok"][-6:]]
                fall_text = f" ✗{len(snap['fallidos'])}" if snap["fallidos"] else ""
                self.strip_hist.value = (" ".join(ult_ok) + fall_text).strip() or ""
                self.strip_bar.visible = False
                self.btn_strip_stop.visible = False
                strip.visible = True
            else:
                if strip.visible:
                    strip.visible = False
            # CRITICO: solo update si el control esta montado en la pagina.
            # Un update prematuro (poll corriendo antes del page.add) lanza
            # AssertionError y MATA el render de Flet -> ventana en blanco.
            # Flet 0.85+: ACCEDER a .page en un control sin montar lanza
            # RuntimeError (antes devolvia None), asi que el check va protegido.
            try:
                montado = getattr(strip, "page", None) is not None
            except RuntimeError:
                montado = False
            if not montado:
                return
            try:
                strip.update()
            except Exception:
                _logger.exception("strip.update() fallo — pista del render en blanco")
        except Exception:
            _logger.exception("_refrescar_strip fallo")

    def _strip_stop(self, e):
        from src.core.capture_service import CAPTURE_STATUS

        if CAPTURE_STATUS.abort_active():
            self.app.show_snackbar(
                "Detención solicitada — abortando request en curso", G360Theme.warning_color()
            )

    def _iniciar_poll_captura(self):
        """Hilo de polling (1s) que mantiene la tira sincronizada con el proceso."""
        if getattr(self, "_poll_iniciado", False):
            return
        self._poll_iniciado = True

        def poll():
            import time as _t

            while True:
                _t.sleep(1.0)
                try:
                    self._refrescar_strip()
                except Exception:
                    _logger.exception("poll strip fallo")

        threading.Thread(target=poll, daemon=True).start()

    def _construir_card_db(self, async_: bool = False) -> ft.Container:
        """Card de estado SQLite con KPIs modernos estilo G360."""
        import flet as ft

        try:
            self.card_db_kpis = ft.Column([], spacing=G360Theme.SPACE_SM)
            self.card_db_status = ft.Text(
                "Calculando…",
                size=12,
                color=G360Theme.text_muted_color(),
            )
            self.card_db_alerta = ft.Text("", size=12, color=G360Theme.warning_color())
            self._db_detalle_visible = False
            self.btn_ver_detalle = ft.TextButton(
                ft.Text("Ver detalle"),
                on_click=self._toggle_db_detalle,
                visible=False,
            )

            self.btn_actualizar_hoy = G360Theme.ghost_button(
                "Actualizar hoy",
                icon=ft.Icons.CLOUD_SYNC,
                on_click=self._actualizar_hoy,
            )
            self.btn_config = ft.IconButton(
                icon=ft.Icons.SETTINGS_OUTLINED,
                icon_size=18,
                tooltip="Configuración de DB",
                on_click=self._abrir_config_db,
            )

            self.card_db_kpis.controls = [
                ft.Row(
                    [
                        ft.ProgressRing(
                            width=16, height=16, stroke_width=2, color=G360Theme.accent_color()
                        ),
                        ft.Text(
                            "Calculando estado de la base…",
                            size=12,
                            color=G360Theme.text_muted_color(),
                        ),
                    ],
                    spacing=G360Theme.SPACE_SM,
                    alignment=ft.MainAxisAlignment.CENTER,
                )
            ]

            self._refrescar_card_db(async_=async_)

            # Banner sintético de estado (Bloque A): 2 líneas. Línea 1 =
            # estado del snapshot + accesos; línea 2 = métricas y alerta.
            # En una sola fila, 4 KPIs + aviso + 2 botones no cabían sin
            # comprimir, y el detalle de meses quedaba sin línea propia.
            self._db_banner_detalle = ft.Container(
                content=self.card_db_alerta,
                alignment=ft.alignment.Alignment(-1, 0),
                visible=self._db_detalle_visible,
            )
            return ft.Container(
                content=ft.Column(
                    [
                        # Línea 1: estado a la izquierda, acciones a la derecha.
                        ft.Row(
                            [
                                self.card_db_status,
                                self.btn_ver_detalle,
                                ft.Container(expand=1),
                                self.btn_actualizar_hoy,
                                self.btn_config,
                            ],
                            spacing=G360Theme.SPACE_MD,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                        # Línea 2: métricas (y alerta en vivo cuando aplica).
                        ft.Row(
                            [self.card_db_kpis, self._db_banner_detalle],
                            spacing=G360Theme.SPACE_MD,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                    ],
                    spacing=G360Theme.SPACE_SM,
                ),
                padding=ft.Padding.symmetric(horizontal=G360Theme.SPACE_MD, vertical=10),
                border_radius=G360Theme.RADIUS_CONTROL,
                bgcolor=G360Theme.surface_color(),
                border=ft.Border.all(1, G360Theme.border_subtle_color()),
            )
        except Exception as exc:
            import logging

            logging.getLogger("g360.ui").exception("_construir_card_db fallo: %s", exc)
            return ft.Container(
                content=ft.Text(
                    f"Card DB no disponible: {exc}", size=12, color=G360Theme.text_muted_color()
                ),
                padding=G360Theme.SPACE_MD,
                border_radius=G360Theme.RADIUS_CONTROL,
                bgcolor=G360Theme.surface_variant_color(),
            )

    def _toggle_db_detalle(self, ev=None):
        """Muestra/oculta la lista de meses incompletos/ausentes del banner.

        `Ver detalle` alterna entre mostrar el detalle inline en la línea 2
        del banner y ocultarlo.
        """
        self._db_detalle_visible = not self._db_detalle_visible
        # Flet 0.85+: TextButton guarda el label en content (str); ya no hay .text.
        # Flet 0.85+: el serializador exige Control en content; un str revienta
        # before_update. Se envuelve en ft.Text.
        self.btn_ver_detalle.content = ft.Text(
            "Ocultar" if self._db_detalle_visible else "Ver detalle"
        )
        self._db_banner_detalle.visible = self._db_detalle_visible
        _safe_update(getattr(self.app, "page", None))

    # LEGADO EN ELIMINACION: `_sincronizar_desde_api` y `_mostrar_resultado_api`
    # ﹣  borradas. El modal `ApiSyncModal` (ver _actualizar_hoy) es el único
    #  camino: login + frescura + sync incremental en un solo flujo sobre
    #  forticor HTTP.
    #
    # El flujo XLS/intranet completo (_panel_intranet, _gestionar_datos,
    # _modal_login_intranet, _iniciar_descarga) se mantiene funcionando pero
    # es accesible solo desde Configuración → Fuentes.

    def _recargar_buscadores_tras_datos(self):
        """Recarga vendedores y clientes tras un cambio de datos.

        Se llama al terminar una captura intranet o un import de cartucho
        exitosos. Sin esto, lo nuevo solo aparece al reiniciar: la card DB
        se refresca sola, pero los dropdowns se cargan una vez al arrancar.
        Corre en background como el resto de las recargas; si algo falla,
        queda para la proxima interaccion (no rompe el flujo).
        """
        import threading

        for nombre in ("_recargar_vendedores_dd", "_recargar_clientes_dd"):
            fn = getattr(self, nombre, None)
            if callable(fn):
                try:
                    threading.Thread(target=fn, daemon=True).start()
                except Exception:
                    pass

    def _refrescar_card_db(self, async_: bool = False):
        """Actualiza los KPIs de la card DB."""
        import logging

        log = logging.getLogger("g360.ui.card_db")
        if async_:
            threading.Thread(
                target=self._refrescar_card_db, kwargs={"async_": False}, daemon=True
            ).start()
            return

        try:
            from src.core import ventas_db
            from src.core.fechas import rango_ui

            info = ventas_db.db_card_info()
            log.debug("db_card_info=%s", info)
            status_text = ""
            status_color = G360Theme.text_muted_color()

            if not info.get("exists"):
                self.card_db_kpis.controls = [
                    ft.Row(
                        [
                            ft.Icon(ft.Icons.STORAGE, size=G360Theme.ICON_HERO, color=G360Theme.text_muted_color()),
                            ft.Text(
                                "Sin base de datos local",
                                size=13,
                                color=G360Theme.text_muted_color(),
                            ),
                        ],
                        alignment=ft.MainAxisAlignment.CENTER,
                    ),
                ]
                self.card_db_status.value = "Primera vez · configura tu base de datos"
                self.card_db_status.color = G360Theme.text_muted_color()
                self.card_db_alerta.value = ""
                self.card_db_alerta.color = ft.Colors.TRANSPARENT
                self.btn_ver_detalle.visible = False
                self.btn_config.visible = True
                self.btn_actualizar_hoy.visible = True
                # Flet 0.85+: .update() sobre un control sin montar lanza
                # RuntimeError (antes era silencioso). En tests la vista se
                # construye sin page, asi que se ignora ese caso.
                try:
                    self.card_db_kpis.update()
                    self.card_db_status.update()
                    self.card_db_alerta.update()
                    self.btn_ver_detalle.update()
                    self.btn_config.update()
                    self.btn_actualizar_hoy.update()
                except RuntimeError:
                    pass
                return

            filas = info.get("filas", 0)
            fmax = info.get("fecha_max")
            fmin = info.get("fecha_min")
            dias_ultimo = info.get("dias_desde_ultimo")
            incompletos = info.get("incompletos", [])
            huecos = info.get("huecos", [])
            nc_count = info.get("nc_asociadas", 0)
            _fila_kpis = []

            def _kpi_chip(icon, valor, color, label):
                # Chip = tile metrica HORIZONTAL (banner compacto): icono +
                # valor + label en línea. Comparte radio, fondo y borde con el
                # badge API para que las surfaces de KPI se lean como una pieza.
                return ft.Container(
                    content=ft.Row(
                        [
                            ft.Icon(icon, size=G360Theme.ICON_INLINE, color=color),
                            ft.Text(valor, size=12, weight=ft.FontWeight.W_700, color=color),
                            ft.Text(label, size=12, color=G360Theme.text_muted_color()),
                        ],
                        spacing=6,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    padding=ft.Padding.symmetric(horizontal=10, vertical=6),
                    border_radius=G360Theme.RADIUS_CHIP,
                    bgcolor=G360Theme.surface_variant_color(),
                    border=ft.Border.all(1, G360Theme.border_subtle_color()),
                )

            # La DB guarda ISO; en pantalla va dd-mm-yyyy (ver src/core/fechas.py).
            cobertura = rango_ui(fmin, fmax) if fmin and fmax else "—"
            chips = [
                _kpi_chip(
                    ft.Icons.DATE_RANGE_OUTLINED,
                    cobertura,
                    G360Theme.accent_color(),
                    "Cobertura",
                ),
                _kpi_chip(
                    ft.Icons.TABLE_CHART_OUTLINED,
                    f"{filas:,}",
                    G360Theme.text_primary_color(),
                    "Filas",
                ),
            ]
            if nc_count:
                chips.append(
                    _kpi_chip(
                        ft.Icons.NOTE_ADD_OUTLINED,
                        f"{nc_count:,}",
                        G360Theme.error_color(),
                        "NC asoc.",
                    )
                )

            _fila_kpis.append(
                ft.Row(
                    chips,
                    spacing=10,
                    # Alineado a la izquierda: en el banner las métricas abren
                    # bajo el texto de estado, y la alerta en vivo se lee a su
                    # derecha en la misma línea.
                    alignment=ft.MainAxisAlignment.START,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                )
            )

            self.card_db_kpis.controls = _fila_kpis

            if incompletos:
                status_text = f"⚠ {len(incompletos)} mes(es) incompleto(s)"
                status_color = G360Theme.warning_color()
            elif huecos:
                status_text = f"⚠ {len(huecos)} mes(es) ausente(s)"
                status_color = G360Theme.warning_color()
            elif dias_ultimo is not None and dias_ultimo <= 1:
                status_text = "✓ Al día"
                status_color = G360Theme.ok_color()
            else:
                status_text = f"Datos: {rango_ui(fmin, fmax, '  ')}"
                status_color = G360Theme.text_muted_color()

            # Asignar valores ANTES de los .update(): si la pagina no esta
            # montada (build sincrono inicial) los .update() levantan
            # AssertionError y el estado queda asignado en el control.
            self.card_db_status.value = status_text
            self.card_db_status.color = status_color
            self.card_db_alerta.value = (
                " · ".join(
                    a
                    for a in [
                        f"Incompletos: {', '.join(incompletos[:4])}" if incompletos else None,
                        f"Ausentes: {', '.join(huecos[:4])}" if huecos else None,
                    ]
                    if a
                )
                or ""
            )
            self.card_db_alerta.color = (
                G360Theme.warning_color() if (incompletos or huecos) else ft.Colors.TRANSPARENT
            )
            # Advertencias del cartucho importado (manifiesto + salud post-
            # importacion): se muestran en la card DB persistente para que
            # el usuario vea las alertas aun despues de cerrar el modal.
            adv_parts: list[str] = []
            for w in getattr(self, "_ultimas_advertencias_cartucho", None) or []:
                adv_parts.append(w)
            salud = getattr(self, "_ultima_salud_cartucho", None) or {}
            if salud and not salud.get("ok", True):
                det = []
                if not salud.get("integridad"):
                    det.append("integridad fallida")
                nm = salud.get("n_vendedores_malformados", 0)
                if nm:
                    det.append(f"{nm} vendedores malformados")
                mi = salud.get("meses_incompletos", 0)
                if mi:
                    det.append(f"{mi} meses incompletos")
                if det:
                    adv_parts.append("Salud DB: " + ", ".join(det))
            if adv_parts:
                self.card_db_alerta.value = " · ".join(adv_parts)
                self.card_db_alerta.color = G360Theme.warning_color()
            # El botón solo aparece cuando hay detalle que mostrar.
            self.btn_ver_detalle.visible = bool(incompletos or huecos)
            self.btn_config.visible = True
            self.btn_actualizar_hoy.visible = True

            try:
                self.card_db_kpis.update()
                self.card_db_status.update()
                self.card_db_alerta.update()
                self.btn_ver_detalle.update()
                self.btn_config.update()
                self.btn_actualizar_hoy.update()
            except Exception:
                pass  # controles sin montar: se pintan al abrir
            log.debug("refresh ok status=%s kpis=%s", status_text, len(self.card_db_kpis.controls))
        except (AssertionError, RuntimeError):
            # Flet lanza esto al pedir update() de un control que todavia no
            # esta en la pagina, y en el build sincrono inicial es lo normal:
            # la card se pinta sola al abrir. Antes se logueaba como
            # exception con traceback en cada arranque.
            # Flet 1.0.x tira RuntimeError ("Control must be added to the page
            # first"); 0.x tiraba AssertionError. Se cazan ambos.
            log.debug("card DB: controles sin montar aun; se pintaran al abrir")
        except Exception:
            log.exception("refrescar_card_db fallo")

    def _construir_seccion_insumos(self, tipo_cfg: dict) -> ft.Column:
        """Sección de adjuntos externos y estado del historial seleccionado."""
        from src.ui.widgets.workflow_section import workflow_section

        if not hasattr(self, "_insumo_files"):
            self._insumo_files = []  # [{"ruta":..., "tipo":..., "lbl":...}]
            self._preview_threads = set()
        self.insumo_hist_panel = ft.Column([], spacing=6)
        self.insumo_list_wrapper = ft.Container(
            content=ft.Column([], spacing=6, scroll=ft.ScrollMode.AUTO),
            border_radius=G360Theme.RADIUS_CONTROL,
            border=ft.Border.all(1, G360Theme.border_subtle_color()),
            padding=10,
            height=220,
            visible=False,
        )
        self.insumo_list = self.insumo_list_wrapper.content
        self.insumo_empty_state = ft.Row([], spacing=G360Theme.SPACE_SM, visible=False)
        self.insumo_browse_btn = ft.FilledButton(
            ft.Text("Añadir archivos"),
            icon=ft.Icons.FOLDER_OPEN_OUTLINED,
            height=G360Theme.BTN_HEIGHT,
            style=ft.ButtonStyle(
                bgcolor=G360Theme.with_opacity(0.12, G360Theme.accent_color()),
                color=G360Theme.accent_text_color(),
                shape=ft.RoundedRectangleBorder(radius=G360Theme.RADIUS_CHIP),
                padding=ft.Padding.symmetric(horizontal=20),
            ),
            on_click=self._insumo_browse_files,
        )
        etiquetas = {
            "lista_precios": "Lista de precios",
            "sku": "Lista de SKU",
            "cantidad": "Cantidades / stock",
            "porcentaje": "Porcentajes / descuentos",
            "mecanica": "Mecánica promocional",
        }
        if self._tipo_incluye("diferencia_stock"):
            # VRS: el archivo combinado (cantidad + precio) ocupa el slot
            # de lista; "cantidad" pasa a ser el override opcional.
            etiquetas["lista_precios"] = "Archivo por SKU (cantidad + precio)"
            etiquetas["cantidad"] = "Override de cantidades (opcional)"
        # Línea y objetivo son parámetros de pantalla; historial viene de
        # SQLite. Solo estos cinco insumos se cargan como archivos.
        insumos_xlsx = [i for i in tipo_cfg.get("insumos", ()) if i in etiquetas]
        if self._tipo_incluye("feria_preventa"):
            # FPE: el archivo único es el requerimiento del evento (SKU +
            # cantidad + descuento) y entra al slot de requerimientos; las
            # etiquetas por nombre de insumo confundirían ("Lista de SKU",
            # "Porcentajes") porque no hay slots separados.
            insumos_xlsx = ["mecanica"]
            etiquetas["mecanica"] = "Requerimientos (SKU + cantidad + descuento)"

        self.insumo_browse_btn.visible = bool(insumos_xlsx)
        # Sin expand: la fila usa wrap=True y un hijo expandido en un Wrap
        # hace castear WrapParentData a FlexParentData (render roto).
        self.insumo_hint = ft.Text(
            (
                "Archivos de apoyo: " + " · ".join(etiquetas[i] for i in insumos_xlsx)
                if insumos_xlsx
                else "Este caso usa el historial seleccionado; no requiere archivos externos."
            ),
            size=G360Theme.TYPE_BODY,
            color=G360Theme.text_muted_color(),
            selectable=True,
        )
        self._pintar_panel_historial()
        self._renderizar_lista_insumos()

        contenido = ft.Column(
            [
                self.insumo_hist_panel,
                ft.Row(
                    [self.insumo_hint, self.insumo_browse_btn],
                    spacing=G360Theme.SPACE_MD,
                    scroll=ft.ScrollMode.AUTO,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                self.insumo_empty_state,
                self.insumo_list_wrapper,
            ],
            spacing=10,
        )
        return workflow_section(
            "Insumos",
            ft.Icons.INVENTORY_2_OUTLINED,
            contenido,
            description="Historial seleccionado y archivos que alimentan este caso.",
            step=4,
        )

    def _insumo_browse_files(self, e):
        """Abre diálogo para seleccionar archivos XLSX."""
        from src.ui.catalog import CATALOGO

        tipos = CATALOGO.get(self.tipo_actual)
        if not tipos:
            return
        insumos = tipos.insumos
        exts = [
            ext
            for ext, ins in [
                ("xlsx", "lista_precios"),
                ("xlsx", "sku"),
                ("xlsx", "cantidad"),
                ("xlsx", "porcentaje"),
                ("xlsx", "mecanica"),
            ]
            if ins in insumos
        ]
        if not exts:
            exts = ["xlsx"]

        def pick():
            try:
                rutas = self.app._pick_files(f"Seleccionar archivo(s) — {', '.join(tipos.label)}")
                if rutas:
                    for ruta in rutas:
                        self._agregar_insumo(ruta)
            except Exception as ex:
                from src.ui.mensajes import mensaje

                self.app.show_snackbar(mensaje(ex, "cargar los datos"), self.app.G360_ERROR)
            finally:
                self.app.hide_loading()
                if self.app.page:
                    self.app.page.update()

        threading.Thread(target=pick, daemon=True).start()

    def _renderizar_lista_insumos(self):
        """Renderiza la lista de archivos cargados."""
        self.insumo_list.controls.clear()
        if not self._insumo_files:
            requiere_archivo = bool(self.insumo_browse_btn.visible)
            self.insumo_list_wrapper.visible = False
            self.insumo_empty_state.visible = requiere_archivo
            self.insumo_empty_state.controls = []
            if requiere_archivo:
                self.insumo_empty_state.controls.extend(
                    [
                        ft.Icon(
                            ft.Icons.UPLOAD_FILE_OUTLINED,
                            size=G360Theme.ICON_FEATURE,
                            color=G360Theme.warning_color(),
                        ),
                        ft.Text(
                            "Aún no agregaste los archivos de apoyo.",
                            size=12,
                            color=G360Theme.text_muted_color(),
                        ),
                    ]
                )
            return
        # Mantener el listado acotado y desplazable al añadir previews;
        # el contenedor no existe visualmente mientras no haya archivos.
        self.insumo_empty_state.visible = False
        self.insumo_list_wrapper.visible = True
        self.insumo_list_wrapper.height = 220
        for i, f in enumerate(self._insumo_files):
            self.insumo_list.controls.append(
                ft.Container(
                    content=ft.Row(
                        [
                            ft.Icon(
                                ft.Icons.DESCRIPTION_OUTLINED,
                                size=G360Theme.ICON_ACTION,
                                color=G360Theme.accent_color(),
                            ),
                            ft.Column(
                                [
                                    ft.Text(
                                        f["lbl"],
                                        size=12,
                                        weight=ft.FontWeight.W_600,
                                        color=G360Theme.text_primary_color(),
                                        overflow=ft.TextOverflow.ELLIPSIS,
                                    ),
                                    ft.Text(
                                        f"→ {'extra' if f.get('tipo_key') == 'extra' else f['tipo']}",
                                        size=G360Theme.TYPE_SUBTITLE,
                                        color=(
                                            G360Theme.warning_color()
                                            if f.get("tipo_key") == "extra"
                                            else G360Theme.text_muted_color()
                                        ),
                                    ),
                                ],
                                spacing=1,
                                expand=True,
                            ),
                            ft.IconButton(
                                icon=ft.Icons.CLOSE,
                                icon_size=16,
                                height=30,
                                width=30,
                                tooltip="Quitar archivo",
                                on_click=lambda _, r=f["ruta"]: self._quitar_insumo(None, r),
                            ),
                        ],
                        spacing=G360Theme.SPACE_SM,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    padding=ft.Padding.symmetric(horizontal=10, vertical=6),
                    bgcolor=G360Theme.surface_variant_color(),
                    border_radius=G360Theme.RADIUS_CHIP,
                )
            )
            # Preview de 5 filas
            if f.get("preview") is not None and f["preview"]["headers"]:
                self.insumo_list.controls.append(
                    self._preview_table_from_data(
                        f["preview"]["headers"], f["preview"]["rows"], f.get("tipo", "")
                    )
                )
            # Iniciar carga de preview en thread (fuera del render)
            elif not f.get("preview_loading") and f["preview"] is None:
                key = f["ruta"]
                if key not in self._preview_threads:
                    self._preview_threads.add(key)
                    threading.Thread(
                        target=self._cargar_preview_insumo, args=(f["ruta"], i, key), daemon=True
                    ).start()

    def _preview_table(self, df, nrows: int = 5) -> ft.DataTable:
        cols_show = [
            c
            for c in ["FECHA", "CLIENTE", "CODIGO", "ARTICULO", "CANTIDAD", "SOLES", "TIPO_DOC"]
            if c in df.columns
        ]
        ncols = [
            ft.DataColumn(
                ft.Text(c, size=10, weight=ft.FontWeight.W_600, color=G360Theme.text_muted_color())
            )
            for c in cols_show
        ]
        data_rows = []
        for _, r in df.head(min(nrows, len(df))).iterrows():
            cells = []
            for c in cols_show:
                val = r.get(c)
                if c == "FECHA" and val:
                    try:
                        val = fecha_ui(pd.Timestamp(val)) if not pd.isna(val) else ""
                    except Exception:
                        val = str(val)[:10]
                elif c == "SOLES":
                    val = f"S/ {float(val or 0):,.2f}" if val is not None else ""
                elif c == "CANTIDAD":
                    val = f"{float(val or 0):,.2f}" if val is not None else ""
                else:
                    val = str(val) if val is not None else ""
                cells.append(ft.DataCell(ft.Text(val, size=10)))
            data_rows.append(ft.DataRow(cells=cells))
        return ft.DataTable(
            columns=ncols,
            rows=data_rows,
            heading_row_height=28,
            heading_row_color=G360Theme.with_opacity(0.15, G360Theme.text_primary_color()),
            horizontal_lines=ft.BorderSide(0.5, G360Theme.border_subtle_color()),
            border_radius=12,
        )

    def _pintar_panel_historial(self):
        """Resume el vínculo con el fragmento buscado, sin repetir su preview."""
        panel = getattr(self, "insumo_hist_panel", None)
        if panel is None:
            return
        panel.controls.clear()
        s = self._hist_fragmento
        df = self.df_historial if s is not None else None
        if not s or df is None or df.empty:
            panel.controls.append(
                ft.Row(
                    [
                        ft.Icon(
                            ft.Icons.HISTORY_OUTLINED, size=G360Theme.ICON_FEATURE, color=G360Theme.text_muted_color()
                        ),
                        ft.Column(
                            [
                                ft.Text(
                                    "Historial aún no seleccionado",
                                    size=12,
                                    weight=ft.FontWeight.W_600,
                                    color=G360Theme.text_primary_color(),
                                ),
                                ft.Text(
                                    "Busca y aplica un fragmento en Datos del caso.",
                                    size=G360Theme.TYPE_BODY,
                                    color=G360Theme.text_muted_color(),
                                ),
                            ],
                            spacing=2,
                            expand=True,
                        ),
                    ],
                    spacing=9,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                )
            )
            return
        panel.controls.append(
            ft.Row(
                [
                    ft.Icon(
                        ft.Icons.CHECK_CIRCLE_OUTLINE, size=G360Theme.ICON_FEATURE, color=G360Theme.success_color()
                    ),
                    ft.Text(
                        "Historial local seleccionado",
                        size=12,
                        weight=ft.FontWeight.W_600,
                        color=G360Theme.text_primary_color(),
                    ),
                ],
                spacing=6,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
        )
        panel.controls.append(
            ft.Row(self._fragmento_badges(s), spacing=6, scroll=ft.ScrollMode.AUTO)
        )

    def _construir_seccion_datos(self) -> ft.Column:
        """Controles para acotar el historial que alimenta el caso actual.

        (*) multi-seleccion via chips. El resultado se aplica como insumo HISTORIAL.
        Si hay pedidos/OC seleccionados, trae las facturas nacidas de esos filtros;
        si ademas hay facturas, se queda con la interseccion.
        """

        # Fechas con default: últimos 30 días SOLO la primera vez; los
        # re-renders (cambio de caso, aplicar fragmento) preservan lo que
        # el usuario eligió (si no, su rango se pierde a mitad de flujo).
        hoy = datetime.now()
        if not hasattr(self, "busq_fd") or not self.busq_fd:
            self.busq_fd = [hoy - timedelta(days=30)]
        if not hasattr(self, "busq_fh") or not self.busq_fh:
            self.busq_fh = [hoy]
        if not hasattr(self, "_detalle_docs"):
            self._detalle_docs: dict[str, dict] = {}

        def _rango_str():
            """Rango activo como 'YYYY-MM-DD' (usado por pickers y búsqueda)."""
            return (
                self.busq_fd[0].strftime("%Y-%m-%d") if self.busq_fd[0] else None,
                self.busq_fh[0].strftime("%Y-%m-%d") if self.busq_fh[0] else None,
            )

        def _invalidar_preview_busqueda():
            """Oculta el resultado anterior cuando cambian sus filtros."""
            self._busq_df = None
            btn = getattr(self, "busq_exec_btn", None)
            if btn is not None:
                btn.visible = False
                btn.disabled = True
            preview = getattr(self, "busq_preview_tbl", None)
            if preview is not None:
                preview.visible = False
            rows = getattr(self, "busq_preview_rows", None)
            if rows is not None:
                rows.controls.clear()
            badges = getattr(self, "busq_badges", None)
            if badges is not None:
                badges.visible = False
                badges.controls.clear()

        # Sin expand: la fila de filtros usa wrap=True y un hijo expandido
        # dentro de un Wrap rompe el render (WrapParentData/FlexParentData).
        self.busq_vend_dd = control_factory.dropdown(
            # Mismo label que el de Reporte de Compras: son el mismo control y
            # se leen como el mismo. El "(opcional: filtra clientes)" no
            # entraba en 260px y hacia que los dos se vieran distintos.
            "Vendedor (opcional)",
            icon=ft.Icons.PERSON_OUTLINED,
            width=control_factory.WIDTH_FILTER,
            search=True,
            hint="Todos los vendedores…",
        )
        # No mostrar un Dropdown gris y vacío durante la carga o cuando
        # el rango no contiene vendedores. El buscador de cliente sigue
        # disponible en ambos casos.
        self.busq_vend_dd.visible = False
        self.busq_vend_dd.disabled = True
        self.busq_vend_status = ft.Text(
            "Cargando vendedores…",
            size=G360Theme.TYPE_BODY,
            color=G360Theme.text_muted_color(),
        )
        # Clientes se eligen desde un botón que abre el picker modal; la búsqueda
        # textual se hace en la barra superior del propio modal (no aquí).
        self.busq_buscar_cli_btn = control_factory.search_button(
            "Buscar cliente",
            ft.Icons.SEARCH,
        )
        self.busq_cli_chips = ft.Row(
            [],
            scroll=ft.ScrollMode.AUTO,
            spacing=6,
            visible=False,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        self.busq_ped_chips = ft.Row(
            [],
            scroll=ft.ScrollMode.AUTO,
            spacing=6,
            visible=False,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        self.busq_oc_chips = ft.Row(
            [],
            scroll=ft.ScrollMode.AUTO,
            spacing=6,
            visible=False,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        self.busq_fac_chips = ft.Row(
            [],
            scroll=ft.ScrollMode.AUTO,
            spacing=6,
            visible=False,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        self.busq_fd_label = control_factory.date_label(
            f"Desde: {fecha_ui(self.busq_fd[0]) if self.busq_fd[0] else 'todas'}"
        )
        self.busq_fh_label = control_factory.date_label(
            f"Hasta: {fecha_ui(self.busq_fh[0]) if self.busq_fh[0] else 'todas'}"
        )
        self.busq_status = ft.Text(
            "Selecciona vendedor", size=12, color=G360Theme.text_muted_color()
        )
        self.busq_badges = ft.Row([], scroll=ft.ScrollMode.AUTO, spacing=6, visible=False)
        self.busq_preview_tbl = ft.Container(
            content=ft.Column([], spacing=0),
            border_radius=G360Theme.RADIUS_CONTROL,
            border=ft.Border.all(1, G360Theme.border_subtle_color()),
            padding=0,
            height=170,
            visible=False,
        )
        self.busq_preview_rows = self.busq_preview_tbl.content

        # ── chips ──
        # Va ANTES de _pintar_chips: el Dropdown del selector multi-cliente se
        # construye allá y guarda esta referencia. Definida después, el
        # `on_change` quedaba apuntando a un nombre que todavía no existía
        # (AttributeError al abrir "Datos del caso" con 2+ clientes).
        def _on_busq_cli_selector_change(_):
            """Cambia el cliente activo para los pickers de documentos."""
            new_cid = self.busq_cli_selector.value
            if new_cid and new_cid != self._busq_active_cid:
                self._busq_active_cid = new_cid
                threading.Thread(
                    target=lambda: _load_detail_for(new_cid),
                    daemon=True,
                ).start()

        def _pintar_chips():
            self.busq_cli_chips.controls = [
                control_factory.chip_cliente(
                    cid, nom, on_delete=lambda _, c=cid: _quitar_cliente(c)
                )
                for cid, nom in self._sel_clientes
            ]
            self.busq_cli_chips.visible = bool(self._sel_clientes)
            btn_rep = getattr(self, "busq_btn_reporte", None)
            if btn_rep is not None:
                btn_rep.disabled = not bool(self._sel_clientes)
            self.busq_ped_chips.controls = [
                control_factory.chip_documento(
                    "pedido", pid, on_delete=lambda _, p=pid: _quitar_pedido(pid)
                )
                for _, pid in self._sel_pedidos
            ]
            self.busq_ped_chips.visible = bool(self._sel_pedidos)
            self.busq_oc_chips.controls = [
                control_factory.chip_documento(
                    "oc", oid, on_delete=lambda _, o=oid: _quitar_orden(oid)
                )
                for _, oid in self._sel_ordenes
            ]
            self.busq_oc_chips.visible = bool(self._sel_ordenes)
            self.busq_fac_chips.controls = [
                control_factory.chip_documento(
                    "factura", fid, on_delete=lambda _, f=fid: _quitar_factura(f)
                )
                for _, fid in self._sel_facturas
            ]
            self.busq_fac_chips.visible = bool(self._sel_facturas)
            # Selector de cliente activo para docs (solo visible con ≥2 clientes)
            if len(self._sel_clientes) > 1:
                if not hasattr(self, "busq_cli_selector") or self.busq_cli_selector is None:
                    self.busq_cli_selector = ft.Dropdown(
                        options=[ft.dropdown.Option(c[0], text=c[1]) for c in self._sel_clientes],
                        value=self._busq_active_cid
                        or (self._sel_clientes[-1][0] if self._sel_clientes else ""),
                        dense=True,
                        # height se omite: el estándar de control_factory no pasa height.
                        # La altura uniforme viene de dense=True + content_padding (12/8).
                        width=220,
                        label=ft.Text(
                            "Cliente:",
                            size=control_factory.TEXT_SIZE,  # 14: coincide con el texto de los inputs (era 11)
                            color=G360Theme.text_muted_color(),
                        ),
                        label_style=ft.TextStyle(size=control_factory.TEXT_SIZE),  # 14: coincide con label size (era 11)
                        content_padding=ft.Padding.symmetric(horizontal=12, vertical=8),  # coincide con CONTENT_PADDING de control_factory (era 8/4)
                        border=ft.OutlineInputBorder(  # igual que control_factory.BORDER_INPUT
                            border_radius=control_factory.RADIUS,  # 12: coincide con RADIUS de control_factory
                            side=ft.BorderSide(1, G360Theme.border_subtle_color()),
                        ),
                        bgcolor=G360Theme.surface_sunken_color(),  # tono hundido, igual que control_factory.COLOR_INPUT
                        color=G360Theme.text_primary_color(),  # texto legible sobre el fondo hundido
                        on_select=_on_busq_cli_selector_change,
                    )
                    self.busq_cli_selector.visible = True
                else:
                    # Refrescar opciones sin perder el valor actual
                    old_val = self.busq_cli_selector.value
                    self.busq_cli_selector.options = [
                        ft.dropdown.Option(c[0], text=c[1]) for c in self._sel_clientes
                    ]
                    self.busq_cli_selector.value = (
                        old_val
                        if old_val in {c[0] for c in self._sel_clientes}
                        else (self._sel_clientes[-1][0] if self._sel_clientes else "")
                    )
                    self.busq_cli_selector.visible = True
            else:
                if hasattr(self, "busq_cli_selector") and self.busq_cli_selector is not None:
                    self.busq_cli_selector.visible = False
            _refresh_doc_buttons()

        def _refresh_doc_buttons():
            """Revela solo los filtros documentales disponibles para el cliente.

            Con múltiples clientes se usa ``_busq_active_cid`` (el seleccionado
            en el dropdown); con uno solo se toma el único cliente.
            """
            has_cli = bool(self._sel_clientes)
            pin = getattr(self, "btn_pin_cli", None)
            if pin is not None:
                pin.visible = has_cli
            prompt = getattr(self, "busq_doc_prompt", None)
            row = getattr(self, "busq_doc_row", None)
            if not has_cli:
                if row is not None:
                    row.visible = False
                if prompt is not None:
                    prompt.value = "Selecciona un cliente para filtrar por pedido, O/C o factura."
                    prompt.visible = True
                return

            # Preferir el cliente activo; fallback al último seleccionado.
            cid = self._busq_active_cid or (self._sel_clientes[-1][0] if self._sel_clientes else "")
            detalle = self._detalle_docs.get(cid)
            if detalle is None:
                if row is not None:
                    row.visible = False
                if prompt is not None:
                    prompt.value = "Cargando pedidos, O/C y facturas del cliente…"
                    prompt.visible = True
                return
            if detalle.get("error"):
                if row is not None:
                    row.visible = False
                if prompt is not None:
                    prompt.value = "No se pudieron cargar los filtros documentales."
                    prompt.visible = True
                return

            opciones = (
                ("busq_doc_ped_btn", "Pedidos", detalle.get("pedidos", 0)),
                ("busq_doc_oc_btn", "Órdenes de compra", detalle.get("ordenes", 0)),
                ("busq_doc_fac_btn", "Facturas", detalle.get("facturas", 0)),
            )
            disponibles = 0
            for attr, label, cantidad in opciones:
                btn = getattr(self, attr, None)
                if btn is not None:
                    btn.visible = cantidad > 0
                    btn.disabled = False
                    btn.content.value = f"{label} · {cantidad}" if cantidad > 0 else label
                    disponibles += cantidad > 0
            if row is not None:
                row.visible = bool(disponibles)
            if prompt is not None:
                prompt.value = (
                    "No hay pedidos, O/C ni facturas disponibles en este rango."
                    if not disponibles
                    else ""
                )
                prompt.visible = not bool(disponibles)

        def _quitar_cliente(cid):
            self._sel_clientes = [c for c in self._sel_clientes if c[0] != cid]
            self._sel_facturas = [f for f in self._sel_facturas if f[0] != cid]
            self._sel_pedidos = [p for p in self._sel_pedidos if p[0] != cid]
            self._sel_ordenes = [o for o in self._sel_ordenes if o[0] != cid]
            self._detalle_docs.pop(cid, None)
            # Si el cliente activo se quitó, reasignar al último disponible.
            if self._busq_active_cid == cid and self._sel_clientes:
                self._busq_active_cid = self._sel_clientes[-1][0]
            elif not self._sel_clientes:
                self._busq_active_cid = ""
            _invalidar_preview_busqueda()
            _invalida_resultado("Cambiaste los documentos; vuelve a ejecutar el cálculo.")
            _pintar_chips()
            if self._sel_clientes:
                threading.Thread(
                    target=lambda: _load_detail_for(self._busq_active_cid),
                    daemon=True,
                ).start()
            self.app.page.update()

        def _invalida_resultado(mensaje):
            """La seleccion de documentos alimenta el calculo: si cambia, el
            resultado previo deja de valer (mismo criterio que los insumos)."""
            if getattr(self, "resultado", None):
                self._invalidar_resultado_por_config(mensaje)

        def _quitar_factura(fid):
            self._sel_facturas = [f for f in self._sel_facturas if f[1] != fid]
            _invalidar_preview_busqueda()
            _invalida_resultado("Cambiaste los documentos; vuelve a ejecutar el cálculo.")
            _pintar_chips()
            self.app.page.update()

        def _quitar_pedido(pid):
            self._sel_pedidos = [p for p in self._sel_pedidos if p[1] != pid]
            _invalidar_preview_busqueda()
            _invalida_resultado("Cambiaste los documentos; vuelve a ejecutar el cálculo.")
            _pintar_chips()
            self.app.page.update()

        def _quitar_orden(oid):
            self._sel_ordenes = [o for o in self._sel_ordenes if o[1] != oid]
            _invalidar_preview_busqueda()
            _invalida_resultado("Cambiaste los documentos; vuelve a ejecutar el cálculo.")
            _pintar_chips()
            self.app.page.update()

        # ── cascada vendedor → clientes ──
        def _on_vendedor(_):
            vid = self.busq_vend_dd.value
            _logger.debug("busq.vendedor.change vid=%r", vid)
            self._search_vend_id = vid
            vopt = next((o for o in self.busq_vend_dd.options if o.key == vid), None)
            nombre_txt = vopt.text if vopt and vopt.text else ""
            nombre_txt = nombre_txt.removeprefix("Favorito · ").split(" (")[0]
            self._search_vend_nom = nombre_txt if nombre_txt else (vid or "")
            self._sel_clientes = []
            self._sel_facturas = []
            self._sel_pedidos = []
            self._sel_ordenes = []
            self._detalle_docs.clear()
            _invalidar_preview_busqueda()
            # Cambiar el vendedor acota el historial: el resultado previo
            # corresponde a otro universo de clientes.
            _invalida_resultado("Cambiaste el vendedor; vuelve a ejecutar el cálculo.")
            _pintar_chips()
            self.app.page.update()
            # El picker modal usa _search_vend_id al abrirse, no hace falta
            # poblar un dropdown oculto aquí.

        self.busq_vend_dd.on_select = _on_vendedor

        # Cargar clientes al iniciar (para interacción inmediata)

        # ── Recarga compartida de clientes (usa fechas + vendedor + busqueda ACTUALES) ──
        def _merge_pinned_clientes(cs: list, pinned_ids: set[str]):
            """Anexa los clientes anclados que no pasan los filtros actuales.

            Sin esto, un anclado sin ventas en el rango/vendedor activo
            desaparece de la lista y parece que el anclaje "no persiste".
            """
            have = {c["id"] for c in cs}
            for pid in pinned_ids:
                if pid in have:
                    continue
                try:
                    pc = self._cli.fetch_client_by_id(pid)
                except Exception:
                    pc = None
                if pc:
                    cs.append(pc)

        def _refrescar_clientes_dd(search: str = ""):
            try:
                fd_str, fh_str = _rango_str()
                q = (search or "").strip()
                _logger.info(
                    "busq.clientes.refresh q=%r vend=%r fd=%r fh=%r",
                    q,
                    self._search_vend_id,
                    fd_str,
                    fh_str,
                )
                # Sin busqueda: top por actividad (render ligero). Con busqueda:
                # LIKE en DB, pueden ser muchos -> limite mayor.
                cs = self._cli.fetch_clientes(
                    vendedor_id=self._search_vend_id or None,
                    fecha_desde=fd_str,
                    fecha_hasta=fh_str,
                    limit=400 if q else 150,
                    search=q or None,
                )
                pinned = set(self._pinned_clientes)
                if pinned:
                    _merge_pinned_clientes(cs, pinned)
                cs.sort(key=lambda c: (c["id"] not in pinned, -c.get("docs", 0)))
                _logger.debug("busq.clientes.result n=%d", len(cs))
                if cs:
                    self.busq_status.value = (
                        f"{len(cs)} clientes con ventas en el rango — agrega uno o varios"
                    )
                    self.busq_status.color = self.app.G360_SUCCESS
                else:
                    self.busq_status.value = (
                        "Sin clientes con facturas/boletas en este rango de fechas"
                    )
                    self.busq_status.color = G360Theme.warning_color()
                # Updates DIRIGIDOS: page.update() global re-renderiza toda la
                # card en cada tecla y se siente lento.
                try:
                    if getattr(self.busq_status, "page", None) is not None:
                        self.busq_status.update()
                except Exception:
                    pass
            except Exception as ex:
                _logger.exception("busq.clientes.refresh_failed")
                self.busq_status.value = f"Error al cargar clientes: {ex}"
                self.busq_status.color = self.app.G360_ERROR
                try:
                    if getattr(self.busq_status, "page", None) is not None:
                        self.busq_status.update()
                except Exception:
                    pass

        # Se guarda la referencia para recargar tras cambios de datos
        # (captura intranet, import de cartucho): sin esto, los clientes
        # nuevos solo aparecen al reiniciar, porque nadie vuelve a llamar
        # a este closure. No cambia nada del comportamiento actual.
        self._recargar_clientes_dd = _refrescar_clientes_dd

        # Cargar clientes al iniciar (para interacción inmediata)
        threading.Thread(target=_refrescar_clientes_dd, daemon=True).start()

        # ── Picker modal de clientes (paginado + multiselección) ──
        # Busca en el campo principal → abre modal con resultados ya filtrados.
        # Sin campo de búsqueda interno: el modal solo selecciona.
        def _abrir_picker_clientes(e=None):
            """Modal de clientes (widget compartido, multi-selección).

            Adopta el mismo control que Reportes de compras para mantener
            simetría entre secciones.
            """
            from src.ui.widgets.cliente_picker import abrir_picker_clientes

            def _on_confirm(elegidos):
                added = []
                for c in elegidos:
                    cid = c["id"]
                    if any(x[0] == cid for x in self._sel_clientes):
                        continue
                    self._sel_clientes.append((cid, c["nombre"]))
                    ventas_db.push_recent("clientes", cid)
                    added.append(cid)
                if not added:
                    self.app.show_snackbar(
                        "Selecciona al menos un cliente nuevo", self.app.G360_WARNING
                    )
                    return
                self._recent_clientes = ventas_db.load_recent("clientes")
                _invalidar_preview_busqueda()
                _pintar_chips()
                threading.Thread(target=_refrescar_clientes_dd, daemon=True).start()
                active_cid = self._busq_active_cid or (
                    self._sel_clientes[-1][0] if self._sel_clientes else ""
                )
                threading.Thread(target=lambda: _load_detail_for(active_cid), daemon=True).start()

            abrir_picker_clientes(
                self.app,
                on_confirm=_on_confirm,
                multiple=True,
                initial={cid for cid, _ in self._sel_clientes},
                vendedor_id=self._search_vend_id,
                fecha_desde=(self.busq_fd[0].strftime("%Y-%m-%d") if self.busq_fd[0] else None),
                fecha_hasta=(self.busq_fh[0].strftime("%Y-%m-%d") if self.busq_fh[0] else None),
                pinned=self._pinned_clientes,
                recent=self._recent_clientes,
            )

        # ── Modals reutilizables para OC / Pedido / Factura ──────────────
        def _abrir_picker_items(
            title: str,
            icon: str,
            fetch_fn,
            item_label_fn,
            sel_list_attr: str,
            chip_row_attr: str,
            quitar_fn,
            btn_color=None,
        ):
            """Modal de selección para OC/pedido/factura — sin búsqueda interna.
            Los items ya vienen filtrados por el cliente seleccionado."""
            page = self.app.page
            if page is None:
                return

            results_col = ft.Column([], spacing=0, scroll=ft.ScrollMode.AUTO, expand=True)
            _checks: dict[str, ft.Checkbox] = {}
            _item_info: dict[str, str] = {}
            _all_items: list = []
            _state = {"q": "", "sel": set()}
            _deb = {"n": 0}
            picker_status = ft.Text(
                "Cargando…", size=G360Theme.TYPE_BODY, color=G360Theme.text_muted_color()
            )

            def _refresh_modal():
                # Update dirigido: no re-renderiza el TextField (evita tartamudeo/pérdida de foco).
                try:
                    results_col.update()
                    picker_status.update()
                except Exception:
                    pass

            def _on_check(iid_, val):
                if val:
                    _state["sel"].add(iid_)
                else:
                    _state["sel"].discard(iid_)

            def _render_rows(items):
                results_col.controls.clear()
                _checks.clear()
                for item in items:
                    iid = item["id"]
                    lbl = item_label_fn(item)
                    _item_info[iid] = lbl
                    cb = ft.Checkbox(
                        value=(iid in _state["sel"]),
                        on_change=lambda e, i=iid: _on_check(i, e.control.value),
                    )
                    _checks[iid] = cb
                    results_col.controls.append(
                        ft.Container(
                            content=ft.Row(
                                [
                                    cb,
                                    ft.Text(
                                        lbl,
                                        size=12,
                                        expand=True,
                                        color=G360Theme.text_primary_color(),
                                    ),
                                ],
                                spacing=6,
                                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                            ),
                            padding=ft.Padding.symmetric(vertical=2),
                            border=ft.Border.only(
                                bottom=ft.BorderSide(1, G360Theme.border_subtle_color())
                            ),
                        )
                    )

            def _toggle_all(val):
                for iid, cb in _checks.items():
                    cb.value = val
                    if val:
                        _state["sel"].add(iid)
                    else:
                        _state["sel"].discard(iid)
                _refresh_modal()

            def _add_selected(_):
                checked = [iid for iid in _state["sel"] if iid in _item_info]
                _logger.debug("picker_items.add_selected title=%r n=%d", title, len(checked))
                added = []
                for iid in checked:
                    sel = getattr(self, sel_list_attr)
                    if any(x[1] == iid for x in sel):
                        continue
                    sel.append(
                        (
                            self._busq_active_cid
                            or (self._sel_clientes[-1][0] if self._sel_clientes else ""),
                            iid,
                        )
                    )
                    getattr(self, chip_row_attr).controls.append(
                        ft.Chip(
                            label=ft.Text(item_label_fn({"id": iid}), size=G360Theme.TYPE_SUBTITLE),
                            on_delete=lambda _, i=iid: quitar_fn(i),
                            delete_icon_color=G360Theme.error_color(),
                            bgcolor=ft.Colors.with_opacity(0.12, G360Theme.section_accent_color()),
                            padding=control_factory.CHIP_PAD,
                        )
                    )
                    added.append(iid)
                if not added:
                    self.app.show_snackbar(
                        f"Selecciona al menos un {title.lower()} nuevo", self.app.G360_WARNING
                    )
                    return
                _invalidar_preview_busqueda()
                _pintar_chips()
                page.pop_dialog()
                if self.app.page:
                    self.app.page.update()

            # Cargar todos los items del cliente (sin paginación, son pocos)
            def _load_all():
                _logger.debug("picker_items.load_start title=%r", title)
                try:
                    items = fetch_fn(None, 999, 0)
                    _all_items.clear()
                    _all_items.extend(items)
                    _apply_filter("")
                    _logger.info(
                        "picker_items.loaded title=%r rows=%d",
                        title,
                        len(items),
                    )
                except Exception:
                    _logger.exception("picker_items.load_failed title=%r", title)
                    picker_status.value = "Error al cargar"
                finally:
                    _refresh_modal()

            def _apply_filter(qq: str):
                qq = (qq or "").strip().lower()
                _state["q"] = qq
                if qq:
                    shown = [it for it in _all_items if qq in str(it.get("id", "")).lower()]
                else:
                    shown = list(_all_items)
                _render_rows(shown)
                picker_status.value = f"{len(shown)} de {len(_all_items)} {title.lower()}(es)" + (
                    f" · filtrando: '{qq}'" if qq else ""
                )
                _logger.debug("picker_items.filter title=%r q=%r n=%d", title, qq, len(shown))
                _refresh_modal()

            def _on_modal_search(e):
                qq = (e.control.value or "").strip()
                _deb["n"] += 1
                my = _deb["n"]

                def w():
                    if my != _deb["n"]:
                        return
                    _apply_filter(qq)

                threading.Timer(0.15, w).start()

            picker_search = ft.TextField(
                label=f"Buscar {title}…",
                dense=True,
                height=42,  # coincide con control_factory.HEIGHT (text_field)
                border=ft.OutlineInputBorder(
                    border_radius=control_factory.RADIUS,
                    side=ft.BorderSide(1, G360Theme.border_subtle_color()),
                ),
                text_size=control_factory.TEXT_SIZE,
                prefix_icon=ft.Icons.SEARCH_OUTLINED,
                expand=True,
                content_padding=control_factory.CONTENT_PADDING,
                bgcolor=control_factory.COLOR_INPUT,
                on_change=_on_modal_search,
                on_submit=lambda e: _apply_filter(e.control.value or ""),
                autofocus=True,
            )

            dlg = ft.AlertDialog(
                title=ft.Row(
                    [
                        ft.Icon(icon, color=self.app.G360_ACCENT),
                        ft.Text(f"Seleccionar {title}", size=14, weight=ft.FontWeight.W_700),
                    ],
                    spacing=G360Theme.SPACE_SM,
                ),
                content=ft.Container(
                    content=ft.Column(
                        [
                            picker_search,
                            results_col,
                            picker_status,
                        ],
                        spacing=2,
                        expand=True,
                    ),
                    width=520,
                    height=400,
                    border=ft.Border.all(1, G360Theme.border_subtle_color()),
                    border_radius=G360Theme.RADIUS_CONTROL,
                    padding=ft.Padding.only(left=G360Theme.SPACE_SM, right=G360Theme.SPACE_SM, top=2, bottom=G360Theme.SPACE_SM),
                ),
                actions=[
                    ft.TextButton(ft.Text("Marcar todo"), on_click=lambda _: _toggle_all(True)),
                    ft.TextButton(ft.Text("Desmarcar"), on_click=lambda _: _toggle_all(False)),
                    ft.FilledButton(
                        ft.Text("Agregar seleccionados"),
                        icon=ft.Icons.ADD,
                        on_click=_add_selected,
                        style=ft.ButtonStyle(bgcolor=btn_color or self.app.G360_ACCENT),
                    ),
                    ft.TextButton(ft.Text("Cerrar"), on_click=lambda _: page.pop_dialog()),
                ],
                actions_alignment=ft.MainAxisAlignment.END,
            )
            _logger.debug("picker_items.open title=%r", title)
            try:
                _load_all()
            except Exception:
                _logger.exception("picker_items.prefill_failed title=%r", title)
            page.show_dialog(dlg)

        def _abrir_picker_ordenes(_):
            _logger.info("picker_items.button ordenes sel_clientes=%d", len(self._sel_clientes))
            if not self._sel_clientes:
                self.app.show_snackbar("Selecciona un cliente primero", self.app.G360_WARNING)
                return
            cid = self._busq_active_cid or (self._sel_clientes[-1][0] if self._sel_clientes else "")
            fd_str, fh_str = _rango_str()
            _logger.info(
                "picker_items.fetch ordenes cid=%r fd=%r fh=%r",
                cid,
                fd_str,
                fh_str,
            )
            _abrir_picker_items(
                title="Orden de Compra",
                icon=ft.Icons.DESCRIPTION_OUTLINED,
                fetch_fn=lambda q, sz, off: [
                    {**o, "id": o["id"]}
                    for o in self._cli.fetch_ordenes_cliente(
                        cid, fecha_desde=fd_str, fecha_hasta=fh_str
                    )
                    if not q or q.lower() in o["id"].lower()
                ][off : off + sz],
                item_label_fn=lambda o: (
                    f"{o['id']} · {o.get('fecha', '')} · {o.get('n_facturas', 0)} fac."
                ),
                sel_list_attr="_sel_ordenes",
                chip_row_attr="busq_oc_chips",
                quitar_fn=_quitar_orden,
                btn_color=G360Theme.with_opacity(0.1, G360Theme.SUCCESS),
            )

        def _abrir_picker_pedidos(_):
            _logger.info("picker_items.button pedidos sel_clientes=%d", len(self._sel_clientes))
            if not self._sel_clientes:
                self.app.show_snackbar("Selecciona un cliente primero", self.app.G360_WARNING)
                return
            cid = self._busq_active_cid or (self._sel_clientes[-1][0] if self._sel_clientes else "")
            fd_str, fh_str = _rango_str()
            _logger.info(
                "picker_items.fetch pedidos cid=%r fd=%r fh=%r",
                cid,
                fd_str,
                fh_str,
            )
            _abrir_picker_items(
                title="Pedido",
                icon=ft.Icons.INVENTORY_2_OUTLINED,
                fetch_fn=lambda q, sz, off: [
                    {**p, "id": p["id"]}
                    for p in self._cli.fetch_pedidos_cliente(
                        cid, fecha_desde=fd_str, fecha_hasta=fh_str
                    )
                    if not q or q.lower() in p["id"].lower()
                ][off : off + sz],
                item_label_fn=lambda p: (
                    f"{p['id']} · {p.get('fecha', '')} · {p.get('n_facturas', 0)} fac."
                ),
                sel_list_attr="_sel_pedidos",
                chip_row_attr="busq_ped_chips",
                quitar_fn=_quitar_pedido,
                btn_color=G360Theme.with_opacity(0.1, G360Theme.ACCENT_3),
            )

        def _abrir_picker_facturas(_):
            _logger.info("picker_items.button facturas sel_clientes=%d", len(self._sel_clientes))
            if not self._sel_clientes:
                self.app.show_snackbar("Selecciona un cliente primero", self.app.G360_WARNING)
                return
            cid = self._busq_active_cid or (self._sel_clientes[-1][0] if self._sel_clientes else "")
            fd_str, fh_str = _rango_str()
            _logger.info(
                "picker_items.fetch facturas cid=%r fd=%r fh=%r",
                cid,
                fd_str,
                fh_str,
            )
            _abrir_picker_items(
                title="Factura",
                icon=ft.Icons.RECEIPT_OUTLINED,
                fetch_fn=lambda q, sz, off: [
                    {**f, "id": f["id"]}
                    for f in self._cli.fetch_facturas_cliente(
                        cid, fecha_desde=fd_str, fecha_hasta=fh_str
                    )
                    if not q or q.lower() in f["id"].lower()
                ][off : off + sz],
                item_label_fn=lambda f: f"{f['id']} · {f.get('fecha', '')}",
                sel_list_attr="_sel_facturas",
                chip_row_attr="busq_fac_chips",
                quitar_fn=_quitar_factura,
                btn_color=G360Theme.with_opacity(0.1, G360Theme.WARNING),
            )

        def _load_detail_for(cid: str):
            """Muestra estadísticas del cliente seleccionado (respetando fechas)."""
            self._detalle_docs.pop(cid, None)
            _refresh_doc_buttons()
            try:
                fd_str = self.busq_fd[0].strftime("%Y-%m-%d") if self.busq_fd[0] else None
                fh_str = self.busq_fh[0].strftime("%Y-%m-%d") if self.busq_fh[0] else None
                os_ = self._cli.fetch_ordenes_cliente(cid, fecha_desde=fd_str, fecha_hasta=fh_str)
                ps = self._cli.fetch_pedidos_cliente(cid, fecha_desde=fd_str, fecha_hasta=fh_str)
                fs = self._cli.fetch_facturas_cliente(cid, fecha_desde=fd_str, fecha_hasta=fh_str)
                self._detalle_docs[cid] = {
                    "ordenes": len(os_),
                    "pedidos": len(ps),
                    "facturas": len(fs),
                }
                _logger.info(
                    "busq.detail cid=%r fd=%r fh=%r oc=%d ped=%d fac=%d",
                    cid,
                    fd_str,
                    fh_str,
                    len(os_),
                    len(ps),
                    len(fs),
                )
            except Exception:
                _logger.exception("busq.detail.load_failed cid=%r", cid)
                self._detalle_docs[cid] = {"error": True}
            finally:
                _refresh_doc_buttons()
                try:
                    if self.app and self.app.page:
                        self.app.page.update()
                except Exception:
                    pass

        # Wire: botón "Buscar cliente" abre el picker (búsqueda dentro del modal)
        self.busq_buscar_cli_btn.on_click = _abrir_picker_clientes

        def _make_date_picker(storage, label_ctl, side):
            def open(_):
                def on_change(ev):
                    storage[0] = ev.control.value
                    fmt = "%d/%m/%Y"
                    label_ctl.value = (
                        f"{side}: {ev.control.value.strftime(fmt)}"
                        if ev.control.value
                        else f"{side}: todas"
                    )
                    label_ctl.color = (
                        self.app.G360_ACCENT if ev.control.value else G360Theme.text_muted_color()
                    )
                    # Los resultados/documentos del rango anterior dejan
                    # de corresponder; evita que sigan pareciendo aplicables.
                    _invalidar_preview_busqueda()
                    self._sel_pedidos = []
                    self._sel_ordenes = []
                    self._sel_facturas = []
                    self._detalle_docs.clear()
                    _pintar_chips()
                    if self._sel_clientes:
                        cid = self._busq_active_cid or (
                            self._sel_clientes[-1][0] if self._sel_clientes else ""
                        )
                        threading.Thread(
                            target=lambda: _load_detail_for(cid),
                            daemon=True,
                        ).start()
                    self.app.page.update()
                    threading.Thread(target=_refrescar_clientes_dd, daemon=True).start()

                picker = ft.DatePicker(
                    first_date=datetime(2021, 1, 1), last_date=datetime.now(), on_change=on_change
                )
                self.app.page.show_dialog(picker)

            return open

        def _pintar_resultado_busqueda(df, estado: str | None = None):
            """Pinta status + badges + preview y habilita 'USAR COMO HISTORIAL'.

            Compartido por la búsqueda (worker) y la reconstrucción de la
            card tras un re-render (mismo estado visual en ambos).
            """
            s = self._fragmento_stats(df)
            ped_txt = f"{s['pedidos']} pedidos · " if s.get("pedidos") else ""
            oc_txt = f"{s['ordenes']} O/C · " if s.get("ordenes") else ""
            self.busq_status.value = estado or (
                f"✓ {len(df):,} filas · {s['clientes']} clientes · "
                f"{ped_txt}{oc_txt}{s['facturas']} facturas · {s['skus']} SKUs"
            )
            self.busq_status.color = self.app.G360_SUCCESS
            self.busq_badges.controls = self._fragmento_badges(s)
            self.busq_badges.visible = True
            self.busq_preview_rows.controls.clear()
            self.busq_preview_rows.controls.append(self._preview_table(df, nrows=5))
            self.busq_preview_tbl.visible = True
            self.busq_exec_btn.disabled = False
            self.busq_exec_btn.visible = True

        # ── Buscar: concatena fragmentos por cliente/factura ──
        def _busq_executar(_):
            if not self._sel_clientes:
                self.app.show_snackbar("Agrega al menos un cliente", self.app.G360_ERROR)
                return
            fd, fh = _rango_str()
            clientes = list(self._sel_clientes)
            facturas = list(self._sel_facturas)
            pedidos = list(self._sel_pedidos)
            ordenes = list(self._sel_ordenes)
            _invalidar_preview_busqueda()
            self.busq_status.value = "Buscando…"
            self.busq_status.color = G360Theme.WARNING
            self.app.page.update()

            def worker():
                try:
                    dfs = []
                    # Agrupar filtros por cliente y lanzar una consulta por cliente
                    ocl_por_cli: dict[str, list] = {}
                    ped_por_cli: dict[str, list] = {}
                    fac_por_cli: dict[str, set] = {}
                    for cli, oid in ordenes:
                        ocl_por_cli.setdefault(cli, []).append(oid)
                    for cli, pid in pedidos:
                        ped_por_cli.setdefault(cli, []).append(pid)
                    if facturas:
                        for cli, fid in facturas:
                            fac_por_cli.setdefault(cli, set()).add(fid)

                    clients_with_filters = set(ocl_por_cli) | set(ped_por_cli)
                    if clients_with_filters:
                        for cli in clients_with_filters:
                            d = self._cli.fetch_historial(
                                id_cliente=cli,
                                id_pedidos=ped_por_cli.get(cli) or None,
                                ordenes=ocl_por_cli.get(cli) or None,
                                fecha_desde=fd,
                                fecha_hasta=fh,
                            )
                            if d is not None and not d.empty and cli in fac_por_cli:
                                # El id de factura es TIPO-SERIE-NRO
                                # ('F01-204-67375'); DOC_ID del historial
                                # es 'TIPO+SERIE-NRO' ('F204-67375'):
                                # sin la variante la interseccion no
                                # calza y el filtro queda vacio.
                                refs = set(fac_por_cli[cli])
                                for fid in fac_por_cli[cli]:
                                    parts = fid.split("-", 2)
                                    if len(parts) >= 3:
                                        refs.add(f"{parts[0][:1]}{parts[1]}-{parts[2]}")
                                d = d[d["DOC_ID"].isin(refs)]
                            dfs.append(d)
                    elif facturas:
                        for cli, fid in facturas:
                            parts = fid.split("-", 2)
                            serie = parts[1] if len(parts) >= 3 else None
                            nro = parts[2] if len(parts) >= 3 else None
                            dfs.append(
                                self._cli.fetch_historial(
                                    id_cliente=cli, serie_doc=serie, nro_doc=nro
                                )
                            )
                    else:
                        for cli, _ in clientes:
                            dfs.append(
                                self._cli.fetch_historial(
                                    id_cliente=cli, fecha_desde=fd, fecha_hasta=fh
                                )
                            )
                    df_no_vacios = [d for d in dfs if d is not None and not d.empty]
                    df = (
                        pd.concat(df_no_vacios, ignore_index=True)
                        if df_no_vacios
                        else pd.DataFrame()
                    )
                    if not df.empty and "FOLIO_UNICO" in df.columns:
                        # Un doc puede tocar varios pedidos seleccionados — dedup por linea
                        fu = df["FOLIO_UNICO"].fillna("").astype(str).str.strip()
                        if (fu != "").any():
                            df = pd.concat(
                                [
                                    df[fu == ""],
                                    df[fu != ""].drop_duplicates(subset=["FOLIO_UNICO", "CODIGO"]),
                                ],
                                ignore_index=True,
                            )
                    self._busq_df = df if not df.empty else None
                    if df.empty:
                        self.busq_status.value = "Sin resultados"
                        self.busq_status.color = self.app.G360_ERROR
                        self.busq_exec_btn.disabled = True
                        self.busq_exec_btn.visible = False
                    else:
                        _pintar_resultado_busqueda(df)
                except Exception as ex:
                    self.busq_status.value = f"Error: {ex}"
                    self.busq_status.color = self.app.G360_ERROR
                    self.busq_exec_btn.disabled = True
                    self.busq_exec_btn.visible = False
                finally:
                    self.app.page.update()

            threading.Thread(target=worker, daemon=True).start()

        self._busq_ejecutar = _busq_executar

        # Reconstruir estado si se re-renderiza la card (tras aplicar fragmento)
        if self._sel_clientes or self._sel_facturas or self._sel_pedidos or self._sel_ordenes:
            _pintar_chips()

        # Jerarquia de la zona (mismo criterio que el panel de Reporte): el
        # peso visual dice cual termina el flujo. "Buscar" APLICA los
        # filtros y es el unico que produce el historial -> principal.
        self.busq_btn = ft.FilledButton(
            content=ft.Row(
                [
                    ft.Icon(
                        ft.Icons.SEARCH_OUTLINED,
                        size=G360Theme.ICON_ACTION,
                        color=G360Theme.on_accent_color(),
                    ),
                    ft.Text("Buscar", color=G360Theme.on_accent_color()),
                ],
                spacing=6,
            ),
            height=control_factory.HEIGHT,
            style=ft.ButtonStyle(
                bgcolor=G360Theme.accent_color(),
                color=G360Theme.on_accent_color(),
            ),
            on_click=self._busq_ejecutar,
        )
        self.busq_exec_btn = G360Theme.accent_button(
            "USAR COMO HISTORIAL",
            icon=ft.Icons.HISTORY,
            on_click=self._aplicar_fragmento,
            disabled=self._busq_df is None or (self._busq_df is not None and self._busq_df.empty),
            width=None,
        )
        self.busq_exec_btn.visible = False
        if self._busq_df is not None and not self._busq_df.empty:
            _pintar_resultado_busqueda(
                self._busq_df,
                estado=(
                    f"✓ Fragmento listo: {len(self._busq_df):,} filas — "
                    + (
                        "aplicado como historial"
                        if self._hist_fragmento
                        else "usa el botón para aplicarlo"
                    )
                ),
            )

        # Puente Búsqueda → Reportes: manda la multi-selección a la card de
        # reportes sin re-pickear clientes (el feature que esperaba `expandir`).
        def _abrir_reporte_desde_busqueda(_):
            if not self._sel_clientes:
                self.app.show_snackbar(
                    "Selecciona al menos un cliente para abrir el reporte de compras",
                    self.app.G360_WARNING,
                )
                return
            fd = self.busq_fd[0] if getattr(self, "busq_fd", None) else None
            fh = self.busq_fh[0] if getattr(self, "busq_fh", None) else None
            # El panel guarda datetime en su state (convención desde su init):
            # date → datetime a medianoche.
            fd_dt = datetime.combine(fd, datetime.min.time()) if fd else None
            fh_dt = datetime.combine(fh, datetime.min.time()) if fh else None
            self.reporte_panel.expandir(
                clientes=list(self._sel_clientes),
                vendedor=self._search_vend_id or None,
                rango=(fd_dt, fh_dt) if fd_dt or fh_dt else None,
            )
            # Con zonas en vistas separadas, llevar al reporte: si no, se
            # genera en una vista que el usuario no esta mirando.
            self.mostrar_reporte()

        # NO es duplicado del boton del header: este lleva la seleccion
        # (clientes + vendedor + rango) al reporte. Por eso no puede
        # llamarse igual ni pesar igual: si se lee como otro "Buscar" el
        # usuario no sabe si consulta o si se lleva lo que ya consulto.
        self.busq_btn_reporte = ft.OutlinedButton(
            content=ft.Row(
                [
                    ft.Text("Llevar al reporte", color=G360Theme.accent_color()),
                    ft.Icon(
                        ft.Icons.ARROW_FORWARD_OUTLINED,
                        size=G360Theme.ICON_ACTION,
                        color=G360Theme.accent_color(),
                    ),
                ],
                spacing=6,
            ),
            height=control_factory.HEIGHT,
            style=ft.ButtonStyle(
                color=G360Theme.accent_color(),
                side=ft.BorderSide(1, G360Theme.accent_color()),
                shape=ft.RoundedRectangleBorder(radius=G360Theme.BTN_RADIUS),
            ),
            tooltip="Abre Reporte de compras con los clientes, el vendedor y el rango ya seleccionados",
            on_click=_abrir_reporte_desde_busqueda,
        )
        self.busq_btn_reporte.disabled = not bool(self._sel_clientes)

        # Cargar vendedores con actividad real (>100 ventas ≈ vendedores de campo)
        def _merge_pinned_vendedores(vends: list, pinned_ids: set[str]):
            """Anexa los vendedores anclados que no superan el umbral de ventas."""
            have = {v["id"] for v in vends}
            for pid in pinned_ids:
                if pid in have:
                    continue
                try:
                    pv = self._cli.fetch_vendedor_by_id(pid)
                except Exception:
                    pv = None
                if pv:
                    vends.append(pv)

        def _cargar_vendedores_dd():
            try:
                vends = self._cli.fetch_vendedores(min_docs=100)
                self._all_vendedores = vends  # cache para el buscador (son pocos)
                pinned_v = set(self._pinned_vendedores)
                if pinned_v:
                    _merge_pinned_vendedores(vends, pinned_v)
                vends.sort(key=lambda v: v["id"] not in pinned_v)
                self.busq_vend_dd.options = [
                    ft.dropdown.Option(
                        key=v["id"],
                        text=("Favorito · " if v["id"] in pinned_v else "")
                        + f"{v['nombre']} ({v.get('codigo', v['id'])})",
                    )
                    for v in vends
                ]
                self.busq_vend_dd.visible = bool(vends)
                self.busq_vend_dd.disabled = not bool(vends)
                btn_pin_vend.visible = bool(vends)
                self.busq_vend_status.visible = not bool(vends)
                if vends:
                    self.busq_vend_status.value = ""
                    if not self._hist_fragmento:
                        self.busq_status.value = (
                            f"{len(vends)} vendedores disponibles; "
                            "puedes filtrar por uno o buscar cliente"
                        )
                        # busq_status es el estado de la BUSQUEDA y su color
                        # es semantico (verde/rojo/ambar). Este conteo es
                        # informativo: si no se resetea hereda el color del
                        # ultimo resultado y un dato neutro se lee como
                        # "todo bien" o como link pulsable.
                        self.busq_status.color = G360Theme.text_muted_color()
                else:
                    self.busq_vend_status.value = (
                        "Sin vendedores disponibles. Busca el cliente directamente."
                    )
                    self.busq_vend_status.color = G360Theme.text_muted_color()
                if self.app.page:
                    self.app.page.update()
                _refrescar_icono_pin_vend()
            except Exception:
                _logger.exception("busq.vendedores.load_failed")
                self.busq_vend_dd.options = []
                self.busq_vend_dd.visible = False
                self.busq_vend_dd.disabled = True
                btn_pin_vend.visible = False
                self.busq_vend_status.value = (
                    "No se pudieron cargar vendedores; busca el cliente directamente."
                )
                self.busq_vend_status.visible = True
                try:
                    if getattr(self.busq_vend_status, "page", None) is not None:
                        self.busq_vend_status.update()
                except Exception:
                    pass

        # Se guarda la referencia para recargar tras cambios de datos
        # (captura intranet, import de cartucho): sin esto, los vendedores
        # nuevos solo aparecen al reiniciar. No cambia el comportamiento.
        self._recargar_vendedores_dd = _cargar_vendedores_dd

        # Build card — fechas arriba, luego filtros cascada
        def _toggle_pin(kind: str, value: str | None):
            """Ancla/quita el valor actual y recarga el dropdown afectado."""
            if not value:
                self.app.show_snackbar(
                    "Selecciona primero un cliente o vendedor", self.app.G360_WARNING
                )
                return
            anclado = ventas_db.toggle_pinned(kind, value)
            if kind == "clientes":
                self._pinned_clientes = ventas_db.load_pinned()["clientes"]
                threading.Thread(target=_refrescar_clientes_dd, daemon=True).start()
            else:
                self._pinned_vendedores = ventas_db.load_pinned()["vendedores"]
                _refrescar_icono_pin_vend()
                threading.Thread(target=_cargar_vendedores_dd, daemon=True).start()
            self.app.show_snackbar(
                ("Anclado: " if anclado else "Quitado de anclados: ") + value,
                self.app.G360_SUCCESS if anclado else G360Theme.text_muted_color(),
            )

        btn_pin_vend = ft.IconButton(
            icon=ft.Icons.PUSH_PIN_OUTLINED,
            icon_size=18,
            tooltip="Anclar vendedor (siempre visible primero)",
            visible=False,
            on_click=lambda _: _toggle_pin("vendedores", self.busq_vend_dd.value),
        )
        self.btn_pin_vend = btn_pin_vend

        def _refrescar_icono_pin_vend():
            """Pin relleno si el vendedor seleccionado está anclado."""
            on = self.busq_vend_dd.value in set(self._pinned_vendedores)
            btn_pin_vend.icon = ft.Icons.PUSH_PIN if on else ft.Icons.PUSH_PIN_OUTLINED
            btn_pin_vend.tooltip = (
                "Quitar anclaje del vendedor" if on else "Anclar vendedor (siempre visible primero)"
            )
            try:
                if getattr(btn_pin_vend, "page", None) is not None:
                    btn_pin_vend.update()
            except Exception:
                pass

        _orig_vend_on_change = self.busq_vend_dd.on_select

        def _vend_on_change_wrap(e):
            _orig_vend_on_change(e)
            _refrescar_icono_pin_vend()

        self.busq_vend_dd.on_select = _vend_on_change_wrap
        _refrescar_icono_pin_vend()
        threading.Thread(target=_cargar_vendedores_dd, daemon=True).start()

        def _pin_clientes(_):
            cids = [cid for cid, _ in self._sel_clientes]
            if not cids:
                self.app.show_snackbar(
                    "Selecciona primero un cliente con 'Buscar cliente'", self.app.G360_WARNING
                )
                return
            state = ventas_db.load_pinned()
            pinned = set(state["clientes"])
            for cid in cids:
                pinned.add(cid) if cid not in pinned else pinned.remove(cid)
            ventas_db.save_pinned(list(pinned), state["vendedores"])
            self._pinned_clientes = list(pinned)
            self.app.show_snackbar(
                f"{'Anclados' if any(c in pinned for c in cids) else 'Quitados'}: {', '.join(cids[:3])}",
                self.app.G360_SUCCESS
                if any(c in pinned for c in cids)
                else G360Theme.text_muted_color(),
            )
            _pintar_chips()
            threading.Thread(target=_refrescar_clientes_dd, daemon=True).start()

        btn_pin_cli = ft.IconButton(
            icon=ft.Icons.PUSH_PIN_OUTLINED,
            icon_size=18,
            tooltip="Anclar clientes seleccionados (siempre visibles primero)",
            visible=False,
            on_click=_pin_clientes,
        )
        self.btn_pin_cli = btn_pin_cli
        # Los filtros documentales no se muestran hasta que el cliente
        # seleccionado tenga opciones disponibles en el rango.
        self.busq_doc_ped_btn = ft.FilledButton(
            ft.Text("Pedidos"),
            icon=ft.Icons.INVENTORY_2_OUTLINED,
            height=32,
            visible=False,
            style=ft.ButtonStyle(
                padding=ft.Padding.symmetric(horizontal=10),
                color=G360Theme.accent_3_color(),
                bgcolor=G360Theme.with_opacity(0.16, G360Theme.ACCENT_3),
            ),
            disabled=not bool(self._sel_clientes),
            on_click=_abrir_picker_pedidos,
        )
        self.busq_doc_oc_btn = ft.FilledButton(
            ft.Text("Órdenes de compra"),
            icon=ft.Icons.DESCRIPTION_OUTLINED,
            height=32,
            visible=False,
            style=ft.ButtonStyle(
                padding=ft.Padding.symmetric(horizontal=10),
                color=G360Theme.ok_color(),
                bgcolor=G360Theme.with_opacity(0.16, G360Theme.SUCCESS),
            ),
            disabled=not bool(self._sel_clientes),
            on_click=_abrir_picker_ordenes,
        )
        self.busq_doc_fac_btn = ft.FilledButton(
            ft.Text("Facturas"),
            icon=ft.Icons.RECEIPT_OUTLINED,
            height=32,
            visible=False,
            style=ft.ButtonStyle(
                padding=ft.Padding.symmetric(horizontal=10),
                color=G360Theme.warning_color(),
                bgcolor=G360Theme.with_opacity(0.16, G360Theme.WARNING),
            ),
            disabled=not bool(self._sel_clientes),
            on_click=_abrir_picker_facturas,
        )
        self.busq_doc_row = ft.Row(
            [
                self.busq_doc_ped_btn,
                self.busq_doc_oc_btn,
                self.busq_doc_fac_btn,
            ],
            spacing=G360Theme.SPACE_SM,
            scroll=ft.ScrollMode.AUTO,
            visible=False,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        self.busq_doc_prompt = ft.Text(
            "Selecciona un cliente para ver sus pedidos, O/C y facturas.",
            size=G360Theme.TYPE_BODY,
            color=G360Theme.text_muted_color(),
        )
        _refresh_doc_buttons()
        if self._sel_clientes:
            init_cid = self._busq_active_cid or self._sel_clientes[-1][0]
            if init_cid not in self._detalle_docs:
                threading.Thread(
                    target=lambda: _load_detail_for(init_cid),
                    daemon=True,
                ).start()
        return ft.Column(
            [
                # Mismo esqueleto de bloques que el panel de Reporte
                # (filters_block): rango/vendedor/cliente arriba, y los
                # documentos que acotan el historial aparte. Aqui NO hay
                # bloque de "salida": en esta zona los documentos son
                # ENTRADA (delimitan el universo), no opciones de empaque.
                control_factory.filters_block(
                    principales=[
                        # El rango estrecha el universo desde el comienzo.
                        ft.Row(
                            [
                                self.busq_fd_label,
                                control_factory.date_button(
                                    _make_date_picker(self.busq_fd, self.busq_fd_label, "Desde"),
                                    "Desde",
                                ),
                                self.busq_fh_label,
                                control_factory.date_button(
                                    _make_date_picker(self.busq_fh, self.busq_fh_label, "Hasta"),
                                    "Hasta",
                                ),
                            ],
                            spacing=G360Theme.SPACE_SM,
                            scroll=ft.ScrollMode.AUTO,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                        ft.Row(
                            [
                                self.busq_vend_dd,
                                btn_pin_vend,
                                self.busq_buscar_cli_btn,
                                btn_pin_cli,
                            ],
                            spacing=6,
                            scroll=ft.ScrollMode.AUTO,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                        self.busq_vend_status,
                        self.busq_cli_chips,
                    ],
                    complementarios=[
                        self.busq_doc_prompt,
                        # Selector de cliente para docs: solo visible con ≥2 clientes.
                        # Aparece antes de los botones para que el usuario sepa
                        # qué cliente está viendo antes de abrir un picker.
                        self.busq_cli_selector,
                        self.busq_doc_row,
                        self.busq_ped_chips,
                        self.busq_oc_chips,
                        self.busq_fac_chips,
                    ],
                    complementarios_header="Acotar documentos",
                ),
                ft.Row(
                    [self.busq_btn, self.busq_btn_reporte, self.busq_exec_btn],
                    spacing=G360Theme.SPACE_SM,
                    alignment=ft.MainAxisAlignment.END,
                    scroll=ft.ScrollMode.AUTO,
                ),
                self.busq_status,
                self.busq_badges,
                self.busq_preview_tbl,
            ],
            spacing=G360Theme.SPACE_SM,
            tight=True,
        )

    def _modal_login_intranet(self, page, on_success, mensaje_previo: str = ""):
        """Modal de login nativo: usuario + contraseña, spinner al verificar.

        on_success(user, password) se llama si la verificacion es exitosa.
        Si falla, muestra error y permite reintentar sin cerrar el modal.
        """
        import flet as ft
        from src.core.capture_service import CaptureService
        from src.core.intranet_client import IntranetClient

        has_creds = CaptureService.has_credentials()

        user_input = control_factory.text_field(
            "Usuario intranet",
            width=280,
            prefix_icon=ft.Icons.PERSON_OUTLINED,
        )
        pass_input = control_factory.text_field(
            "Contraseña",
            width=280,
            prefix_icon=ft.Icons.LOCK_OUTLINED,
            password=True,
            can_reveal_password=True,
        )
        if has_creds:
            u_saved, _ = CaptureService.credentials()
            user_input.value = u_saved

        login_status = ft.Text(mensaje_previo, size=12, color=G360Theme.text_muted_color())
        spinner = ft.ProgressRing(width=20, height=20, stroke_width=2, visible=False)

        btn_verificar = ft.FilledButton(
            ft.Text("Verificar"),
            height=38,
            width=280,
            style=ft.ButtonStyle(bgcolor=self.app.G360_ACCENT),
            on_click=lambda e: on_verify(e),
        )

        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Row(
                [
                    ft.Icon(ft.Icons.VPN_KEY_OUTLINED, color=self.app.G360_ACCENT),
                    ft.Text("Acceder a intranet", size=13, weight=ft.FontWeight.W_700),
                ],
                spacing=6,
            ),
            content=ft.Column(
                [
                    user_input,
                    pass_input,
                    ft.Row(
                        [spinner, login_status],
                        spacing=6,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                ],
                spacing=6,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                tight=True,
            ),
            actions=[
                btn_verificar,
                ft.TextButton(ft.Text("Cancelar"), on_click=lambda _: page.pop_dialog()),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )

        def on_verify(_):
            import logging

            logging.getLogger("g360").info(
                "on_verify CALLED with user=%r", (user_input.value or "").strip()
            )
            u = (user_input.value or "").strip()
            p = (pass_input.value or "").strip()
            if not u or not p:
                login_status.value = "✗ Ingresa usuario y contraseña"
                login_status.color = self.app.G360_ERROR
                page.update()
                return

            # Desactivar controles mientras verifica
            user_input.disabled = True
            pass_input.disabled = True
            btn_verificar.disabled = True
            spinner.visible = True
            login_status.value = "Verificando credenciales..."
            login_status.color = self.app.G360_ACCENT
            page.update()

            def worker():
                import time

                try:
                    cli = IntranetClient(u, p, timeout=90.0)
                    try:
                        ok, msg = cli.verify_credentials()
                    finally:
                        cli.close()
                    if not ok:
                        login_status.value = f"✗ Acceso denegado — {msg}"
                        login_status.color = self.app.G360_ERROR
                        try:
                            page.update()
                        except Exception:
                            pass
                    else:
                        CaptureService.save_credentials(u, p)
                        login_status.value = f"✓ {msg}"
                        login_status.color = self.app.G360_SUCCESS
                        try:
                            page.update()
                        except Exception:
                            pass
                        time.sleep(0.3)
                        # Cerrar modal y continuar (directo; page.pop_dialog() funciona desde worker en 1.0.5)
                        try:
                            page.pop_dialog()
                        except Exception as ex:
                            import logging

                            logging.getLogger("g360").exception("pop_dialog fallo: %s", ex)
                        try:
                            page.update()
                        except Exception:
                            pass
                        time.sleep(0.5)
                        try:
                            on_success(u, p)
                        except Exception as ex:
                            import logging

                            logging.getLogger("g360").exception("on_success fallo: %s", ex)
                except Exception as ex:
                    login_status.value = f"✗ Error: {ex}"
                    login_status.color = self.app.G360_ERROR
                    try:
                        page.update()
                    except Exception:
                        pass
                finally:
                    user_input.disabled = False
                    pass_input.disabled = False
                    btn_verificar.disabled = False
                    spinner.visible = False
                    try:
                        page.update()
                    except Exception as ex:
                        import logging

                        logging.getLogger("g360").exception("page.update() final fallo: %s", ex)

            threading.Thread(target=worker, daemon=True).start()

        btn_verificar.on_click = on_verify

        page.show_dialog(dlg)

    def _actualizar_hoy(self, e):
        """Un clic: actualización incremental por intranet hasta hoy.

        Sin API: delega al flujo intranet (`_iniciar_descarga`), que descarga
        día por día desde la última fecha con datos (con overlap de ingresos
        tardíos) y respeta días cerrados. El modal `ApiSyncModal` se eliminó.

        Gate previo: sin credenciales recientes (verify_credentials_fresh
        <24 h) se abre el modal de login y solo tras el OK arranca la
        descarga. Así el usuario nunca se topa con un "sin usuario" a mitad
        de camino.
        """
        page = self.app.page
        if page is None:
            return

        # Siempre se pide login para verificar credenciales antes de descargar.
        # Usar page.run_thread porque _iniciar_descarga es síncrono (lanza un worker thread propio).
        self._modal_login_intranet(
            page,
            on_success=lambda _u, _p: page.run_thread(lambda: self._iniciar_descarga(page)),
            mensaje_previo="Confirma tus credenciales para actualizar",
        )

    def _iniciar_descarga(self, page):
        """Inicia la descarga desde el ultimo dato hasta hoy (post-login)."""
        import time

        from src.core import ventas_db
        from src.core.capture_service import CaptureService

        self.btn_actualizar_hoy.disabled = True
        page.update()

        status = ft.Text("Iniciando...", size=12, color=G360Theme.text_muted_color())
        progress = ft.ProgressBar(value=0, visible=False, width=320)
        log_ctl = ft.Text(
            "", size=G360Theme.TYPE_SUBTITLE, color=G360Theme.text_muted_color(), max_lines=10
        )
        abort_flag = threading.Event()
        _last_ui2 = [0.0]
        _svc_activo2 = [None]
        btn_stop2 = ft.TextButton(
            ft.Text("Detener"),
            on_click=lambda _: _svc_activo2[0].abort() if _svc_activo2[0] else abort_flag.set(),
            visible=False,
        )

        dlg = ft.AlertDialog(
            title=ft.Row(
                [
                    ft.Icon(ft.Icons.SYNC, color=self.app.G360_ACCENT),
                    ft.Text("Actualizando a hoy", size=14, weight=ft.FontWeight.BOLD),
                ],
                spacing=G360Theme.SPACE_SM,
            ),
            content=ft.Container(
                content=ft.Column(
                    [status, progress, log_ctl], spacing=G360Theme.SPACE_SM, tight=True, scroll=ft.ScrollMode.AUTO
                ),
                width=360,
                height=400,
                padding=ft.Padding.symmetric(horizontal=8, vertical=4),
            ),
            actions=[
                btn_stop2,
                ft.TextButton(
                    ft.Text("Cerrar"),
                    on_click=lambda _: page.pop_dialog(),
                ),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
            inset_padding=ft.Padding.all(G360Theme.SPACE_LG),
            content_padding=ft.Padding.all(G360Theme.SPACE_SM),
        )
        page.show_dialog(dlg)
        page.update()
        time.sleep(0.5)

        def on_prog(stage, message, pct):
            try:
                # Updates dirigidos (page.update() completo desde worker congela)
                if pct is not None:
                    progress.visible = True
                    progress.value = max(0.0, min(1.0, pct))
                if stage == "chunk":
                    btn_stop2.visible = True
                if message:
                    log_ctl.value = (
                        log_ctl.value + "\n" + f"[{datetime.now().strftime('%H:%M:%S')}] {message}"
                    )[-3000:]
                    status.value = message.split("\n")[-1][:120]
                page.update()
            except Exception as ex:
                import logging

                logging.getLogger("g360").exception("on_prog fallo: %s", ex)

        def worker():
            try:
                ventas_db.init_db()
                status.value = "Iniciando descarga..."
                status.update()
                svc = CaptureService(progress_cb=on_prog, abort_event=abort_flag)
                svc.mode_label = "Actualizar a hoy"
                _svc_activo2[0] = svc
                resumen = svc.update_from_last()
                _svc_activo2[0] = None
                if resumen.get("abortado"):
                    status.value = "Actualización detenida"
                    status.color = G360Theme.warning_color()
                    status.update()
                elif resumen.get("chunks_fallidos") or resumen.get("dias_fallidos"):
                    status.value = f"Parcial: {resumen.get('filas', 0)} filas (ver failed_*.json)"
                    status.color = G360Theme.warning_color()
                    status.update()
                else:
                    status.value = f"✓ Al día: {resumen.get('filas', 0)} filas"
                    status.color = self.app.G360_SUCCESS
                    status.update()
                    time.sleep(0.4)
                    # 1) Snackbar ANTES de cerrar: page.pop_dialog() desde el hilo worker
                    #    lanza RuntimeError (event loop) y si va después se traga
                    #    la snackbar. Primero avisamos, luego cerramos protegido.
                    try:
                        self.app.show_snackbar(
                            f"Historial actualizado (+{resumen.get('filas', 0)} filas)",
                            self.app.G360_SUCCESS,
                        )
                    except Exception:
                        pass
                    time.sleep(0.6)
                    try:
                        page.run_thread(lambda: page.pop_dialog())
                    except Exception:
                        pass
            except Exception as ex:
                status.value = f"Error: {ex}"
                status.color = self.app.G360_ERROR
            finally:
                _svc_activo2[0] = None
                self.btn_actualizar_hoy.disabled = False
                try:
                    self.btn_actualizar_hoy.update()
                except Exception:
                    pass
                self._refrescar_card_db()

        threading.Thread(target=worker, daemon=True).start()

    def _panel_intranet(self, page, mensaje_previo: str = ""):
        """Panel de descarga por intranet (login + primera carga/actualizar/extender/importar).

        Reutilizable dentro del modal de tabs. Retorna (content, actions).
        """
        import time

        import flet as ft
        from src.core import ventas_db
        from src.core.capture_service import CaptureService

        has_db = ventas_db.db_exists()
        has_creds = CaptureService.has_credentials()

        def _estado_db_txt():
            return ventas_db.coverage_summary()

        # ── Texto guía contextual ──
        _sync_hint = ""
        try:
            from src.core.db_network import buscar_db_remota

            _fuente = buscar_db_remota()
            if _fuente:
                _sync_hint = (
                    f"• Fuente detectada: {_fuente['ruta_corta']} "
                    f"({_fuente['size_mb']:.0f} MB, {_fuente['mtime']})\n"
                )
        except Exception:
            pass
        if not has_db:
            guia_texto = (
                "No tienes historial local. Elige una opción:\n"
                "• Sincronizar desde la DB fuente (g360-db-ventas)\n"
                "• Descargar desde la intranet (necesitas credenciales)\n"
                "• Copiar de otra PC en tu red (más rápido si un compañero ya descargó)"
            )
        elif has_creds:
            guia_texto = (
                "Tienes credenciales guardadas. Conecta para ver la fecha de la "
                "última actualización y continuar desde allí hasta hoy."
            )
        else:
            guia_texto = (
                "Ingresa tus credenciales para actualizar el historial, o usa la opción "
                "«Fuentes» para copiar desde otra PC."
            )
        guia_txt = ft.Text(
            (_sync_hint + guia_texto).rstrip(),
            size=12,
            color=G360Theme.text_muted_color(),
        )

        # ── Zona A: conexión (login) — visible al abrir ──
        user_input = control_factory.text_field(
            "Usuario intranet",
            width=220,
        )
        if has_creds:
            u_saved, _ = CaptureService.credentials()
            user_input.value = u_saved
        pass_input = control_factory.text_field(
            "Contraseña",
            width=220,
            password=True,
            can_reveal_password=True,
        )
        login_status = ft.Text(mensaje_previo, size=12, color=G360Theme.text_muted_color())
        btn_conectar = ft.FilledButton(
            ft.Text("🔌 Conectar y guardar"),
            on_click=None,
            height=38,
            width=220,
            style=ft.ButtonStyle(bgcolor=self.app.G360_ACCENT),
            tooltip="Verifica y guarda tu usuario/clave (necesarios para actualizar)",
        )
        btn_sync_db = ft.TextButton(
            ft.Text("🔄 Sincronizar DB fuente"),
            on_click=None,
            tooltip="Copia el historial.db actualizado de la DB fuente (g360-db-ventas)",
        )
        dd_anyos = control_factory.dropdown(
            "Ventana",
            width=control_factory.WIDTH_FILTER,
            value="10",
        )
        dd_anyos.options = [
            ft.dropdown.Option("5", "5 años"),
            ft.dropdown.Option("10", "10 años"),
            ft.dropdown.Option("all", "Todos"),
        ]
        btn_sync_parcial = ft.FilledButton(
            ft.Text("⬇ Cargar años desde fuente"),
            on_click=None,
            height=38,
            style=ft.ButtonStyle(
                bgcolor=ft.Colors.with_opacity(0.15, self.app.G360_ACCENT),
                color=self.app.G360_ACCENT,
            ),
            tooltip="Copia de la DB fuente (g360-db-ventas) solo los últimos N años (más rápido que la descarga vía intranet)",
        )
        login_box = ft.Column(
            [
                ft.Row(
                    [
                        ft.Icon(ft.Icons.VPN_KEY_OUTLINED, size=G360Theme.ICON_FEATURE, color=self.app.G360_ACCENT),
                        ft.Text("Conexión a intranet", size=12, weight=ft.FontWeight.W_600),
                    ],
                    spacing=G360Theme.SPACE_SM,
                ),
                ft.Row([user_input, pass_input], spacing=G360Theme.SPACE_SM),
                login_status,
                btn_conectar,
                ft.Row([btn_sync_db], alignment=ft.MainAxisAlignment.CENTER),
                ft.Row(
                    [dd_anyos, btn_sync_parcial], alignment=ft.MainAxisAlignment.CENTER, spacing=G360Theme.SPACE_SM
                ),
                ft.Text(
                    "Carga inicial: copia solo la ventana elegida de la DB fuente "
                    "(5, 10 o todos los años) sin descargar por intranet.",
                    size=G360Theme.TYPE_BODY,
                    color=G360Theme.text_muted_color(),
                    text_align=ft.TextAlign.CENTER,
                ),
            ],
            spacing=G360Theme.SPACE_SM,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            visible=True,
        )

        # ── Zona B: descarga — visible solo tras conectar OK ──
        badge_conectado = ft.Row(
            [
                ft.Icon(ft.Icons.CHECK_CIRCLE, size=G360Theme.ICON_FEATURE, color=self.app.G360_SUCCESS),
                ft.Text(
                    "", size=12, weight=ft.FontWeight.BOLD, color=self.app.G360_SUCCESS, expand=True
                ),
            ],
            spacing=G360Theme.SPACE_SM,
        )
        db_status = ft.Text("Calculando cobertura…", size=12, color=G360Theme.text_muted_color())

        def _fill_db_status():
            try:
                db_status.value = _estado_db_txt()
                if page:
                    page.update()
            except Exception:
                _logger.exception("db_status fallo")

        threading.Thread(target=_fill_db_status, daemon=True).start()
        cap_status = ft.Text("", size=12, color=G360Theme.text_muted_color())

        # Botón único: continuar la descarga desde el último dato guardado hasta hoy
        btn_update = ft.FilledButton(
            ft.Text("🔄 Actualizar hasta hoy"),
            on_click=None,
            height=40,
            width=200,
            style=ft.ButtonStyle(
                bgcolor=self.app.G360_ACCENT,
                padding=ft.Padding.symmetric(horizontal=G360Theme.SPACE_XL, vertical=10),
            ),
            disabled=not has_creds,
            tooltip="Descarga desde el último día con datos hasta hoy",
        )
        btn_stop = ft.TextButton(ft.Text("Detener"), on_click=None, visible=False)
        progress = ft.ProgressBar(value=0, visible=False, width=480)
        log_ctl = ft.Text(
            "", size=G360Theme.TYPE_SUBTITLE, color=G360Theme.text_muted_color(), max_lines=14
        )
        descarga_box = ft.Column(
            [
                badge_conectado,  # estado de conexión + credenciales
                guia_txt,  # última actualización visible en db_status
                db_status,  # fecha del último dato y cobertura
                btn_update,  # única acción: desde la última fecha hasta hoy
                cap_status,
                progress,
                log_ctl,
            ],
            spacing=G360Theme.SPACE_SM,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            visible=False,
        )

        abort_flag = threading.Event()
        _last_ui = [0.0]
        _svc_activo = [None]
        _ui_lock = threading.Lock()

        def _upd(*controles):
            with _ui_lock:
                for c in controles:
                    try:
                        if getattr(c, "page", None) is None:
                            continue
                        c.update()
                    except Exception:
                        _logger.exception("update de UI fallo (%s)", type(c).__name__)

        def set_busy(busy: bool):
            btn_conectar.disabled = busy
            btn_update.disabled = busy
            btn_stop.visible = busy
            try:
                btn_conectar.update()
                btn_update.update()
                btn_stop.update()
            except Exception:
                pass

        def append_log(msg: str):
            log_ctl.value = (log_ctl.value + "\n" + msg)[-4000:]

        def on_progress(stage: str, message: str, pct):
            try:
                # SOLO updates dirigidos y SERIALIZADOS via _upd(): updates
                # concurrentes desde worker/heartbeat/poll corrompen el render.
                now = time.time()
                objetivos = []
                if pct is not None:
                    progress.visible = True
                    progress.value = max(0.0, min(1.0, pct))
                    objetivos.append(progress)
                if message:
                    append_log(f"[{datetime.now().strftime('%H:%M:%S')}] {message}")
                    objetivos.append(log_ctl)
                _upd(*objetivos)
                if stage in ("preparacion", "fin") and now - _last_ui[0] >= 0.5:
                    _last_ui[0] = now
                    _upd(db_status)
            except Exception:
                _logger.exception("on_progress fallo")

        def conectar(_):
            """Login real contra la intranet. Si falla, no se revela la descarga."""
            u = (user_input.value or "").strip()
            p = (pass_input.value or "").strip()
            if not u or not p:
                login_status.value = "✗ Ingresa usuario y contraseña"
                login_status.color = self.app.G360_ERROR
                page.update()
                return
            user_input.disabled = True
            pass_input.disabled = True
            btn_conectar.disabled = True
            login_status.value = "Conectando a la intranet..."
            login_status.color = self.app.G360_ACCENT
            self.app.show_loading("Verificando credenciales...")
            page.update()

            def worker():
                from src.core.intranet_client import IntranetClient

                cli = IntranetClient(u, p, timeout=90.0)
                try:
                    ok, msg = cli.verify_credentials()
                except Exception as ex:
                    ok, msg = False, f"Error inesperado: {ex}"
                finally:
                    cli.close()
                if not ok:
                    login_status.value = f"✗ Acceso denegado — {msg}"
                    login_status.color = self.app.G360_ERROR
                    user_input.disabled = False
                    pass_input.disabled = False
                    btn_conectar.disabled = False
                    self.app.hide_loading()
                    page.update()
                    return
                CaptureService.save_credentials(u, p)
                badge_conectado.controls[1].value = f"Conectado — {msg}"
                db_status.value = _estado_db_txt()
                btn_update.disabled = False
                login_box.visible = False
                descarga_box.visible = True
                self.app.hide_loading()
                page.update()

            threading.Thread(target=worker, daemon=True).start()

        def stop(_):
            abort_flag.set()
            svc = _svc_activo[0]
            if svc is not None:
                svc.abort()  # cierra el socket: rompe requests en vuelo al instante
            append_log(
                f"[{datetime.now().strftime('%H:%M:%S')}] ⏹ Detención solicitada — abortando request en curso..."
            )

        def _fmt_duracion(seg: float) -> str:
            seg = int(max(0, seg))
            if seg < 60:
                return f"{seg}s"
            m, s = divmod(seg, 60)
            if m < 60:
                return f"{m}m {s:02d}s"
            h, m = divmod(m, 60)
            return f"{h}h {m:02d}m"

        # Estimacion medida en produccion (bench 07/09/2026): mes completo ~2.4 min
        # (GET 10s + POST 134s); dia suelto ~17.5s. Margen del 25%.
        SEG_POR_MES = 180
        SEG_POR_DIA = 25

        def _estimar(n_meses: int = 0, n_dias: int = 0) -> str:
            seg = n_meses * SEG_POR_MES + n_dias * SEG_POR_DIA
            return _fmt_duracion(max(60, seg * 1.25))

        def confirmar_actualizar(_):
            """Alerta de tiempo estimado + confirmación: desde el último dato hasta hoy."""
            if not ventas_db.db_exists():
                self.app.show_snackbar(
                    "Sin historial local: usa '🔄 Sincronizar DB fuente' o '📂 Importar archivo .db'",
                    self.app.G360_ERROR,
                )
                return
            est = _estimar(0, 7)
            detalle = "Solo los últimos 7 días (overlap de seguridad)"

            def iniciar_confirmado(_):
                page.pop_dialog()
                _ejecutar_captura(est)  # update_from_last: última fecha → hoy

            def cancelar_confirmado(_):
                page.pop_dialog()

            dlg_confirm = ft.AlertDialog(
                modal=True,
                title=ft.Row(
                    [
                        ft.Icon(ft.Icons.SCHEDULE, color=G360Theme.warning_color()),
                        ft.Text("Tiempo estimado de descarga", size=14, weight=ft.FontWeight.BOLD),
                    ],
                    spacing=G360Theme.SPACE_SM,
                ),
                content=ft.Column(
                    [
                        ft.Row(
                            [
                                ft.Icon(ft.Icons.HOURGLASS_TOP, size=G360Theme.ICON_EMPTY_LG, color=G360Theme.warning_color()),
                                ft.Text(est, size=G360Theme.TYPE_DISPLAY, weight=ft.FontWeight.BOLD),
                            ],
                            spacing=G360Theme.SPACE_MD,
                            alignment=ft.MainAxisAlignment.CENTER,
                        ),
                        ft.Text(detalle, size=12, color=G360Theme.text_muted_color()),
                        ft.Text(
                            "La intranet es lenta (~1 min por mes). Puedes detener en cualquier momento "
                            "con el botón 'Detener'; lo ya descargado queda guardado en SQLite.",
                            size=12,
                            color=G360Theme.text_muted_color(),
                        ),
                    ],
                    spacing=10,
                    tight=True,
                ),
                actions=[
                    ft.TextButton(ft.Text("Cancelar"), on_click=cancelar_confirmado),
                    ft.FilledButton(
                        ft.Text("✓ Iniciar descarga"),
                        on_click=iniciar_confirmado,
                        style=ft.ButtonStyle(bgcolor=self.app.G360_ACCENT),
                    ),
                ],
                actions_alignment=ft.MainAxisAlignment.END,
            )
            page.show_dialog(dlg_confirm)

        def _ejecutar_captura(est_txt: str):
            cap_status.value = "Preparando SQLite local..."
            cap_status.color = self.app.G360_ACCENT
            progress.visible = True
            progress.value = 0
            log_ctl.value = ""
            set_busy(True)
            page.update()

            def _ts() -> str:
                return datetime.now().strftime("%H:%M:%S")

            def worker():
                t_ini = None
                ultimo_msg = [0.0]  # heartbeat: detecta procesos trabados
                try:
                    # 1) Preparación del SQLite (etapa visible)
                    ventas_db.init_db()
                    append_log(f"[{_ts()}] 🗄️ SQLite listo: {ventas_db.db_path()}")
                    _upd(log_ctl)

                    # 2) Captura con ETA en vivo (login ya validado al conectar)
                    from src.core.capture_service import CaptureService as _CS

                    t_ini = time.time()
                    user, pwd = _CS.credentials()

                    def on_progress_eta(stage: str, message: str, pct):
                        ultimo_msg[0] = time.time()
                        if pct and t_ini:
                            elapsed = time.time() - t_ini
                            eta = _fmt_duracion(elapsed / pct * (1 - pct))
                            message = f"{message}  ⏱ restante ~{eta} (est. inicial {est_txt})"
                        on_progress(stage, message, pct)

                    svc = CaptureService(progress_cb=on_progress_eta, abort_event=abort_flag)
                    svc.mode_label = "Actualizar hasta hoy"
                    _svc_activo[0] = svc
                    # Heartbeat: si no llega mensaje en 60s, avisar en el log
                    # (no interrumpe: solo diagnostico de procesos trabados)
                    corriendo = [True]

                    def heartbeat():
                        while corriendo[0]:
                            time.sleep(10)
                            if not corriendo[0]:
                                break
                            silencio = time.time() - ultimo_msg[0]
                            if silencio >= 60:
                                etapa = (
                                    "POST export (server generando XLS)"
                                    if silencio < 300
                                    else "sin respuesta del server"
                                )
                                on_progress(
                                    "heartbeat",
                                    f"[{_ts()}] ⏳ {silencio:.0f}s sin eventos — probablemente {etapa}; sigue vivo, espera o Detén",
                                    None,
                                )

                    threading.Thread(target=heartbeat, daemon=True).start()
                    try:
                        resumen = svc.update_from_last()  # última fecha → hoy
                    finally:
                        corriendo[0] = False
                    if resumen.get("abortado"):
                        cap_status.value = "Captura detenida por el usuario"
                        cap_status.color = G360Theme.warning_color()
                    elif resumen.get("chunks_fallidos") or resumen.get("dias_fallidos"):
                        cap_status.value = (
                            f"Parcial: {resumen.get('filas', 0)} filas · "
                            f"{len(resumen.get('chunks_fallidos', []) + resumen.get('dias_fallidos', []))} chunks fallidos (ver data/failed_*.json)"
                        )
                        cap_status.color = G360Theme.warning_color()
                    else:
                        dur_real = _fmt_duracion(time.time() - t_ini) if t_ini else "?"
                        cap_status.value = (
                            f"OK: {resumen.get('filas', 0)} filas en {dur_real} "
                            f"(dedup eliminó {resumen.get('dedup_eliminadas', 0)})"
                        )
                        cap_status.color = self.app.G360_SUCCESS
                    append_log(f"[{_ts()}] {cap_status.value}")
                    if resumen.get("nc_nd_huerfanas"):
                        append_log(
                            f"[{_ts()}] ℹ️ {resumen['nc_nd_huerfanas']} NC/ND con factura fuera del rango (esperan descarga de meses previos)"
                        )
                    _upd(cap_status)
                    db_status.value = _estado_db_txt()
                    _upd(db_status)
                    self._refrescar_card_db()
                    if not resumen.get("abortado"):
                        # Hay datos nuevos (OK o parcial): los buscadores
                        # tienen que verlos sin reiniciar.
                        self._recargar_buscadores_tras_datos()
                except Exception as ex:
                    cap_status.value = f"Error: {ex}"
                    cap_status.color = self.app.G360_ERROR
                    append_log(f"[{_ts()}] {cap_status.value}")
                    _upd(cap_status)
                finally:
                    progress.visible = False
                    try:
                        _upd(progress)
                    except Exception:
                        pass
                    set_busy(False)

            threading.Thread(target=worker, daemon=True).start()

        # Nota: importar archivo .db vive en la pestaña Fuentes
        # (con comparativa + confirmación). Aquí solo queda el sync
        # automático desde la DB fuente conocida.

        def sincronizar(_):
            """Copia el historial.db de la DB fuente (g360-db-ventas), con snapshot consistente."""
            login_status.value = "Buscando DB fuente..."
            page.update()

            def run():
                from src.core.db_network import buscar_db_remota, sincronizar_desde_remota

                t0 = time.time()
                try:
                    info = buscar_db_remota()
                    if not info:
                        login_status.value = (
                            "✗ No se encontró la DB fuente (g360-db-ventas). "
                            "Configura la variable G360_DB_ORIGEN con su carpeta."
                        )
                        login_status.color = self.app.G360_ERROR
                        page.update()
                        return
                    set_busy(True)
                    try:
                        res = sincronizar_desde_remota(progress_cb=lambda *_a: None)
                        dur = time.time() - t0
                        login_status.value = (
                            f"✓ Sincronizado con la fuente en {dur:.0f}s: "
                            f"{res.get('filas', 0):,} filas "
                            f"({res.get('fecha_min')} a {res.get('fecha_max')})"
                        )
                        login_status.color = self.app.G360_SUCCESS
                        db_status.value = _estado_db_txt()
                        _upd(db_status)
                        self._refrescar_card_db()
                        btn_update.disabled = False
                        descarga_box.visible = True
                    finally:
                        set_busy(False)
                except Exception as ex:
                    login_status.value = f"✗ Sync con la fuente falló: {ex}"
                    login_status.color = self.app.G360_ERROR
                page.update()

            threading.Thread(target=run, daemon=True).start()

        # Sin API: `sincronizar_api` se eliminó (el backend queda en cuarentena,
        # sin entry points en la UI).

        def _datos_nuevos(_res):
            """Refresca la UI solo si el sync trajo filas nuevas."""
            db_status.value = _estado_db_txt()
            _upd(db_status)
            self._refrescar_card_db()
            btn_update.disabled = False
            descarga_box.visible = True

        def cargar_parcial(_):
            """Copia de la DB fuente solo la ventana elegida (5/10/todos años)."""
            sel = dd_anyos.value
            anyos = None if sel == "all" else int(sel)
            login_status.value = "Buscando DB fuente..."
            login_status.color = G360Theme.text_muted_color()
            page.update()

            def run():
                from src.core.db_network import sincronizar_desde_remota_parcial

                t0 = time.time()
                try:
                    set_busy(True)
                    try:
                        res = sincronizar_desde_remota_parcial(anyos=anyos)
                        dur = time.time() - t0
                        ventana = "todos los años" if anyos is None else f"últimos {anyos} años"
                        desde = (
                            f" · desde {res.get('fecha_corte')}"
                            if res.get("fecha_corte")
                            else " · data completa"
                        )
                        login_status.value = (
                            f"✓ Cargados {res.get('filas', 0):,} filas ({ventana}{desde}) "
                            f"de {res.get('origen')} en {dur:.0f}s"
                        )
                        login_status.color = self.app.G360_SUCCESS
                        db_status.value = _estado_db_txt()
                        _upd(db_status)
                        self._refrescar_card_db()
                        btn_update.disabled = False
                        descarga_box.visible = True
                    finally:
                        set_busy(False)
                except Exception as ex:
                    login_status.value = f"✗ Carga desde fuente falló: {ex}"
                    login_status.color = self.app.G360_ERROR
                page.update()

            threading.Thread(target=run, daemon=True).start()

        btn_conectar.on_click = conectar
        btn_sync_db.on_click = sincronizar
        btn_sync_parcial.on_click = cargar_parcial
        pass_input.on_submit = conectar
        btn_update.on_click = confirmar_actualizar
        btn_stop.on_click = stop

        content = ft.Column(
            [
                login_box,
                descarga_box,
            ],
            spacing=G360Theme.SPACE_SM,
            tight=True,
            scroll=ft.ScrollMode.AUTO,
        )
        return content, [btn_stop]

    def _gestionar_datos(self, e, mensaje_previo: str = ""):
        """Modal standalone de descarga por intranet (wrapper del panel)."""
        import flet as ft

        page = self.app.page
        if page is None:
            self.app.show_snackbar(
                "No hay página disponible para abrir el diálogo", self.app.G360_ERROR
            )
            return
        content, actions = self._panel_intranet(page, mensaje_previo)
        # AlertDialog NO acepta width (Flet 0.28): el ancho va en el contenido.
        # Estaba en el dialogo y reventaba al abrir el "Modo avanzado".
        dlg = ft.AlertDialog(
            title=ft.Row(
                [
                    ft.Icon(ft.Icons.CLOUD_DOWNLOAD_OUTLINED, color=self.app.G360_ACCENT),
                    ft.Text(
                        "Acceso al historial de ventas (intranet)",
                        size=14,
                        weight=ft.FontWeight.W_700,
                    ),
                ],
                spacing=G360Theme.SPACE_SM,
            ),
            content=ft.Container(content=content, width=520),
            actions=actions
            + [ft.TextButton(ft.Text("Cerrar"), on_click=lambda _: page.pop_dialog())],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        page.show_dialog(dlg)

    def sugerir_carga_inicial(self, page, info: dict):
        """Modal de primera carga (PC nueva): hay una DB fuente y la local
        está vacía. Pregunta qué ventana copiar — 5, 10 o todos los años — o
        bien permite importar un cartucho (.zip) en lugar de copiar la DB
        fuente de 2.5 GB por la red local."""
        import flet as ft

        # En una PC nueva lo natural es recibir el .zip del cartucho, no copiar
        # la DB fuente de 2.5 GB por la red local.
        ruta = info.get("ruta_corta") or info.get("ruta") or ""
        size_mb = info.get("size_mb", 0)
        mtime = info.get("mtime", "")
        ruta_corta = ruta
        # La ruta larga (48+ chars) no debe romper el layout del AlertDialog.
        if len(ruta_corta) > 60:
            ruta_corta = ruta_corta[:57] + "..."
        fuente_lineas = []
        if ruta:
            fuente_lineas.append(f"Fuente: {ruta_corta}")
        if size_mb:
            fuente_lineas.append(f"{size_mb:.0f} MB · {mtime}".strip(" ·"))
        elif mtime:
            fuente_lineas.append(mtime)
        fuente_txt = "\n".join(fuente_lineas) if fuente_lineas else "—"

        dd = control_factory.dropdown(
            "Ventana de años",
            width=control_factory.WIDTH_FILTER,
            value="10",
        )
        dd.options = [
            ft.dropdown.Option("5", "5 años"),
            ft.dropdown.Option("10", "10 años"),
            ft.dropdown.Option("all", "Todos"),
        ]
        status = ft.Text("", size=12, color=G360Theme.text_muted_color())
        btn = ft.FilledButton(
            ft.Text("Cargar historial"),
            height=38,
            style=ft.ButtonStyle(bgcolor=self.app.G360_ACCENT),
        )
        btn_cartucho = ft.FilledButton(
            ft.Text("Importar cartucho (.zip)"),
            height=38,
            style=ft.ButtonStyle(bgcolor=self.app.G360_ACCENT),
        )
        dlg = ft.AlertDialog(
            title=ft.Row(
                [
                    ft.Icon(ft.Icons.CLOUD_SYNC_OUTLINED, color=self.app.G360_ACCENT),
                    ft.Text("Bienvenido — primera carga", size=14, weight=ft.FontWeight.W_700),
                ],
                spacing=G360Theme.SPACE_SM,
            ),
            content=ft.Container(
                content=ft.Column(
                    [
                        ft.Text(
                            "Se encontró una DB fuente con ventas ya capturadas:\n"
                            f"{fuente_txt}\n\n"
                            "Elige cuánto cargar. 10 años cubre todo el período de "
                            "reconocimiento; 5 es más liviano; 'Todos' replica la fuente "
                            "completa. "
                            "O traé un cartucho (.zip) exportado de otra PC y cárgalo en su lugar.",
                            size=12,
                        ),
                        dd,
                        status,
                    ],
                    spacing=G360Theme.SPACE_SM,
                    tight=True,
                ),
                width=420,
            ),
            actions=[
                btn,
                btn_cartucho,
                ft.TextButton(ft.Text("Más tarde"), on_click=lambda _: page.pop_dialog()),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        estado = [True]

        def _run():
            anyos = None if dd.value in (None, "all") else int(dd.value)
            btn.disabled = True
            status.value = "Cargando desde la fuente (puede tardar un poco)..."
            status.color = self.app.G360_ACCENT
            page.update()
            try:
                from src.core.db_network import sincronizar_desde_remota_parcial

                res = sincronizar_desde_remota_parcial(anyos=anyos)
            except Exception as ex:
                btn.disabled = False
                status.value = f"✗ Carga falló: {ex}"
                status.color = self.app.G360_ERROR
                page.update()
                return
            if not estado[0]:
                return
            page.pop_dialog()
            estado[0] = False
            self._refrescar_card_db()
            page.update()
            self.app.show_snackbar(
                f"Historial cargado: {res.get('filas', 0):,} filas desde la fuente",
                self.app.G360_SUCCESS,
            )

        btn.on_click = lambda _: threading.Thread(target=_run, daemon=True).start()

        def _elegir_cartucho_modal(_):
            def pick():
                ruta_elegida = None
                try:
                    ruta_elegida = self.app._pick_file(
                        "Elegir cartucho (.zip), CARTUCHO.json o historial.db",
                        allowed_extensions=["zip", "json", "db", "sqlite"],
                    )
                except Exception:
                    pass
                if not ruta_elegida:
                    return
                from pathlib import Path

                p = Path(ruta_elegida)
                if p.suffix.lower() == ".db":
                    objetivo = p
                elif p.suffix.lower() == ".zip":
                    objetivo = p
                else:
                    # CARTUCHO.json (u otro): importar su carpeta contenedora.
                    objetivo = p.parent
                # Validar antes de lo pesado: leer el manifiesto es instantáneo.
                try:
                    from src.core.cartucho import previsualizar_cartucho

                    previsualizar_cartucho(objetivo)
                except Exception as ex:
                    status.value = f"✗ No se pudo leer el manifiesto: {ex}"
                    status.color = self.app.G360_ERROR
                    page.update()
                    return
                # Importar en background con feedback visible (snackbar).
                self._importar_cartucho_accion(page, status, objetivo)

            btn_cartucho.disabled = True
            status.value = "Elegí el archivo del cartucho..."
            page.update()
            threading.Thread(target=pick, daemon=True).start()

        btn_cartucho.on_click = _elegir_cartucho_modal
        page.show_dialog(dlg)

    def _importar_cartucho_accion(self, page, status, carpeta, forzar=""):
        """Importa un cartucho en background con feedback de progreso.

        Extraído de la closure `_importar_cartucho` de `_panel_gestion` para
        poder reutilizarla desde el modal de primera carga sin duplicar la
        lógica del import ni el snackbar. `page` y `status` se pasan como
        parámetros; el snackbar sticky cubre el caso de que el modal se cierre.
        """
        from pathlib import Path
        from src.core.cartucho import importar_cartucho

        if not isinstance(carpeta, Path):
            carpeta = Path(carpeta)

        # Snapshot previo para mostrar delta despues.
        filas_previas = 0
        try:
            from src.core import ventas_db as _vdb

            if _vdb.db_exists():
                _c = _vdb.connect(readonly=True)
                try:
                    filas_previas = _c.execute("SELECT COUNT(*) FROM ventas").fetchone()[0]
                finally:
                    _c.close()
        except Exception:
            pass

        status.value = (
            f"Importando cartucho ({filas_previas:,} filas actuales)…\n  Esperando resultado."
        )
        status.color = self.app.G360_ACCENT
        try:
            page.update()
        except Exception:
            pass

        # --- Snackbar persistente de progreso (U1/U2/U5) ---
        # El status vive dentro del modal: si el usuario lo cierra, la
        # importacion sigue corriendo en background y sin snackbar no hay
        # ninguna señal visible. Por eso avisamos fuera del modal.
        try:
            self.app.show_snackbar(
                f"Importando cartucho ({filas_previas:,} filas actuales)...",
                self.app.G360_ACCENT,
                sticky=True,
            )
        except Exception:
            pass

        _ultimo_aviso = [0.0]

        def run():
            import time  # monotonic para throttlear avisos de progreso

            def _prog(etapa: str, msg: str):
                try:
                    status.value = msg
                    page.update()
                except Exception:
                    pass
                # Progreso visible aunque el modal este cerrado: actualiza
                # el snackbar sticky, limitado a una vez cada ~800 ms para
                # no saturar el hilo de UI (Flet no aguanta refresh
                # continuos desde un worker).
                try:
                    ahora = time.monotonic()
                    if ahora - _ultimo_aviso[0] >= 0.8:
                        _ultimo_aviso[0] = ahora
                        self.app.show_snackbar(
                            msg, self.app.G360_ACCENT, sticky=True
                        )
                except Exception:
                    pass

            try:
                r = importar_cartucho(carpeta, forzar=forzar, progress_cb=_prog)
                modo = r.get("modo", "?")
                det_parts = []
                color = self.app.G360_SUCCESS
                lines = []
                # Advertencias del manifiesto y salud post-importacion: se
                # muestran en el status y se guardan para la card DB persistente.
                warnings_man = r.get("warnings_manifiesto", [])
                salud = r.get("salud", {})
                self._ultimas_advertencias_cartucho = warnings_man
                self._ultima_salud_cartucho = salud

                # --- Resumen del modo aplicado ---
                if modo == "reemplazar":
                    n_dias = r.get("dias_reconstruidos", 0)
                    n_meses = r.get("meses_recalculados", 0)
                    alias_nuevos = r.get("sidecar", {}).get("alias_nuevos", 0)
                    alias_conf = len(r.get("sidecar", {}).get("alias_conflictos", []))
                    n_filas_nuevas = r.get("filas_finales", "?")
                    det_parts.append(f"{n_dias:,} días reconstruidos")
                    if n_meses:
                        det_parts.append(f"{n_meses} meses recalculados")
                    if alias_nuevos:
                        det_parts.append(f"{alias_nuevos} alias nuevos")
                    if alias_conf:
                        det_parts.append(f"⚠ {alias_conf} conflictos O/C")
                        color = self.app.G360_WARNING
                    delta = (
                        n_filas_nuevas - filas_previas
                        if isinstance(n_filas_nuevas, int)
                        else "?"
                    )
                    if delta > 0:
                        det_parts.append(f"+{delta:,} filas")
                    elif delta == 0:
                        det_parts.append("misma cantidad de filas")
                    lines.append(f"✓ REEMPLAZADO · {modo}")
                else:
                    m = r.get("merge", {})
                    n_folios = m.get("folios", 0)
                    n_filas_merge = m.get("filas", 0)
                    alias_nuevos = r.get("sidecar", {}).get("alias_nuevos", 0)
                    alias_conf = len(r.get("sidecar", {}).get("alias_conflictos", []))
                    det_parts.append(f"{n_folios:,} folios / {n_filas_merge:,} filas traídos")
                    if alias_nuevos:
                        det_parts.append(f"{alias_nuevos} alias nuevos")
                    if alias_conf:
                        det_parts.append(f"⚠ {alias_conf} conflictos O/C")
                        color = self.app.G360_WARNING
                    delta = n_filas_merge
                    lines.append(f"✓ ACTUALIZADO · {modo}")

                # Frescura de la copia.
                try:
                    from src.core.cartucho import frescura_cartucho as _fr
                    from src.core.fechas import fecha_hora_ui as _fhu

                    _man = r.get("manifiesto", {}) or {}
                    if _man.get("en"):
                        _txt = f"Generado {_fhu(_man['en'], _man['en'])}"
                        if _fr(_man["en"]):
                            _txt += f" ({_fr(_man['en'])})"
                        if _man.get("por"):
                            _txt += f" por {_man['por']}"
                        det_parts.append(_txt.strip())
                except Exception:
                    pass

                if det_parts:
                    lines.append("  " + " · ".join(det_parts))

                # Delta de filas (antes vs despues).
                if filas_previas:
                    filas_nuevas = r.get("filas_finales", "?")
                    if isinstance(filas_nuevas, int):
                        diff = filas_nuevas - filas_previas
                        if diff > 0:
                            lines.append(f"  {filas_previas:,} → {filas_nuevas:,} (+{diff:,})")
                        elif diff == 0:
                            lines.append(
                                f"  {filas_previas:,} → {filas_nuevas:,} (sin cambios)"
                            )
                        else:
                            lines.append(f"  {filas_previas:,} → {filas_nuevas:,} ({diff:,})")

                # Timestamp de carga/reemplazo.
                try:
                    from src.core.fechas import fecha_hora_ui as _fhu

                    _imp = r.get("importado_en")
                    if _imp:
                        lines.append(f"  cargado {_fhu(_imp, _imp)}")
                except Exception:
                    pass

                # Salud post-importacion.
                if salud:
                    salud_ok = salud.get("ok", False)
                    if not salud_ok:
                        color = self.app.G360_WARNING
                        lines.append("⚠ DB con problemas tras importar:")
                    fmin = salud.get("fecha_min")
                    fmax = salud.get("fecha_max")
                    if fmin and fmax:
                        lines.append(f"  rango: {fmin} → {fmax}")
                    mc = salud.get("meses_cubiertos", 0)
                    mi = salud.get("meses_incompletos", 0)
                    rm = salud.get("rango_meses")
                    if mc:
                        lines.append(
                            f"  {mc} meses{' · ' + rm if rm else ''}"
                            + (f" · ⚠ {mi} incompletos" if mi else "")
                        )
                    if not salud.get("integridad"):
                        lines.append("  ⚠ integridad fallida")
                    nm = salud.get("n_vendedores_malformados", 0)
                    if nm:
                        lines.append(f"  ⚠ {nm} vendedores malformados")
                    # Resumen de salud para la card DB: detalles en una linea.
                    if not salud_ok:
                        det = []
                        if not salud.get("integridad"):
                            det.append("integridad fallida")
                        if nm:
                            det.append(f"{nm} vendedores malformados")
                        if mi:
                            det.append(f"{mi} meses incompletos")
                        if det:
                            lines.append("⚠ Salud DB: " + ", ".join(det))

                # Advertencias de consistencia del manifiesto (data_quality,
                # price_unitario, retencion, etc.). Cada una con prefijo.
                for w in warnings_man:
                    lines.append(f"⚠ manifiesto: {w}")

                status.value = "\n".join(lines)
                status.color = color
                try:
                    page.update()
                except Exception:
                    pass
                self._refrescar_card_db()
                # El import cambio la DB: los buscadores tienen que ver
                # lo nuevo sin reiniciar. Vale para reemplazar y mergear.
                self._recargar_buscadores_tras_datos()

                # --- Aviso de fin (U3/U4) ---
                # Reemplazamos el snackbar de progreso sticky por uno de
                # resultado NO sticky, para que no quede pegado despues de
                # terminar. hide_snackbar() cierra el actual y avisa si hay
                # cola; luego show_snackbar sticky=False lo muestra.
                try:
                    self.app.hide_snackbar()
                except Exception:
                    pass
                try:
                    resumen = "  ".join(lines)
                    if len(resumen) > 160:
                        resumen = resumen[:157] + "..."
                    self.app.show_snackbar(
                        resumen or "Importacion terminada.",
                        color,
                        sticky=False,
                    )
                except Exception:
                    pass
            except Exception as ex:
                status.value = f"✗ No se pudo importar: {ex}"
                status.color = self.app.G360_ERROR
                try:
                    page.update()
                except Exception:
                    pass
                # --- Aviso de error al finalizar (U3/U4) ---
                try:
                    self.app.hide_snackbar()
                except Exception:
                    pass
                try:
                    err_msg = str(ex)
                    if len(err_msg) > 160:
                        err_msg = err_msg[:157] + "..."
                    self.app.show_snackbar(
                        f"✗ No se pudo importar: {err_msg}",
                        self.app.G360_ERROR,
                        sticky=False,
                    )
                except Exception:
                    pass
            try:
                page.update()
            except Exception:
                pass

        threading.Thread(target=run, daemon=True).start()
