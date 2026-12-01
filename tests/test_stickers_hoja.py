"""Tipo de trabajo y hoja: predeterminado, plantillas obligatorias y textos de la pantalla."""

import io
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from servicios.stickers import plantillas

from test_stickers_api import app, bitacora, cliente  # noqa: F401
from test_stickers_temporales import _temporal
from test_stickers_trabajos import (
    _abrir, _carpeta_trabajos, _crear, _cuerpo, _tarjeta, usuario,  # noqa: F401
)


RAIZ = Path(__file__).resolve().parents[1]
PLANTILLA = RAIZ / "tests" / "fixtures" / "plantilla_tabloide.pdf"


def _con_corte(tarjeta, plantilla):
    cuerpo = _cuerpo(tarjeta)
    cuerpo["estado"].update(tipo="con_corte", plantilla=plantilla)
    cuerpo["calculo"].update(tipo="con_corte", plantilla=plantilla)
    return cuerpo


def _subir_plantilla(cliente, nombre="Tabloide"):  # noqa: F811
    return cliente.post(
        "/stickers/api/plantillas", content_type="multipart/form-data",
        data={"archivo": (io.BytesIO(PLANTILLA.read_bytes()), "t.pdf"), "nombre": nombre,
              "hoja_fisica": "tabloide"},
    ).get_json()["plantilla"]


# --- Guardar y abrir ------------------------------------------------------------

def test_no_se_guarda_un_corte_sin_plantilla(cliente, app, usuario):  # noqa: F811
    cuerpo = _con_corte(_tarjeta(_temporal(cliente)), None)
    respuesta = cliente.post("/stickers/api/trabajos", json=cuerpo)
    assert respuesta.status_code == 400
    assert respuesta.get_json()["error"] == "Elige una plantilla antes de guardar."
    assert not _carpeta_trabajos(app).exists()


def test_con_plantilla_si_se_guarda(cliente, usuario):  # noqa: F811
    slug = _subir_plantilla(cliente)["slug"]
    cuerpo = _con_corte(_tarjeta(_temporal(cliente)), slug)
    trabajo = cliente.post("/stickers/api/trabajos", json=cuerpo).get_json()["trabajo"]
    assert _abrir(cliente, trabajo["id"]).get_json()["estado"]["plantilla"] == slug


def test_un_trabajo_anterior_sin_plantilla_se_abre_con_sus_tarjetas(cliente, app, usuario):  # noqa: F811
    tarjetas = [_tarjeta(_temporal(cliente), cantidad=7, forma="circulo", alto_mm=50),
                _tarjeta(_temporal(cliente), color_fondo="#00FF00")]
    trabajo = _crear(cliente, *tarjetas)
    # Antes se podía guardar con corte usando las marcas propias.
    ficha = _carpeta_trabajos(app) / f"{trabajo['id']}.json"
    datos = json.loads(ficha.read_text())
    datos["estado"].update(tipo="con_corte", plantilla=None)
    ficha.write_text(json.dumps(datos))
    estado = _abrir(cliente, trabajo["id"]).get_json()["estado"]
    assert (estado["tipo"], estado["plantilla"]) == ("con_corte", None)
    for guardada, original in zip(estado["disenos"], tarjetas):
        del guardada["url_mini"]
        assert guardada == original


# --- Reglas de la pantalla -------------------------------------------------------

def _pantalla(expresion, **datos):
    """Evalúa en Node las reglas de static/stickers/migracion.js."""
    guion = ("const m = require(process.argv[1]); const d = JSON.parse(process.argv[2]);"
             f"console.log(JSON.stringify({expresion}));")
    proceso = subprocess.run(
        ["node", "-e", guion, str(RAIZ / "static" / "stickers" / "migracion.js"), json.dumps(datos)],
        capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    assert proceso.returncode == 0, proceso.stderr
    return json.loads(proceso.stdout)


con_node = pytest.mark.skipif(shutil.which("node") is None,
                              reason="se necesita Node para probar la pantalla")
TARJETAS = [{"id": "a" * 32, "cantidad": 3, "forma": "silueta", "ancho_mm": 40}]


@con_node
def test_un_trabajo_nuevo_es_de_solo_impresion():
    vacio = {"tipo": "con_corte", "disenos": [], "trabajo": None}
    assert _pantalla("[m.TIPO_INICIAL, m.alEntrar(d.e).tipo]", e=vacio) == ["sin_corte", "sin_corte"]
    for conserva in ({**vacio, "disenos": TARJETAS}, {**vacio, "trabajo": {"id": "x"}}):
        assert _pantalla("m.alEntrar(d.e)", e=conserva) == conserva


@con_node
@pytest.mark.parametrize("tipo, plantilla, lista, esperado", [
    ("con_corte", None, [], "sin_plantilla"),
    ("con_corte", None, None, "sin_plantilla"),
    ("con_corte", "t", [{"slug": "t", "valida": True}], None),
    ("con_corte", "t", [{"slug": "t", "valida": False}], "no_disponible"),
    ("con_corte", "t", [], "no_disponible"),
    ("con_corte", "t", None, None),  # sin red no se descarta la elegida
    ("sin_corte", None, [], None),
])
def test_cuando_pide_elegir_plantilla(tipo, plantilla, lista, esperado):
    estado = {"tipo": tipo, "plantilla": plantilla, "disenos": TARJETAS}
    salida = _pantalla("{r: m.revisarPlantilla(d.e, d.l), e: d.e}", e=estado, l=lista)
    assert salida == {"r": esperado, "e": estado}  # no toca las tarjetas ni nada más


# --- Paso Hoja plegable ----------------------------------------------------------

HOJA = {"preset": "tabloide", "ancho_mm": 215.9, "alto_mm": 279.4, "margen_mm": 5,
        "orientacion": "vertical"}


@con_node
@pytest.mark.parametrize("estado, esperado", [
    ({"tipo": "sin_corte", "hoja": HOJA}, "Solo impresión · 12×18 vertical · margen 0.50"),
    ({"tipo": "sin_corte", "hoja": {**HOJA, "preset": "carta", "orientacion": "horizontal"}},
     "Solo impresión · Carta horizontal · margen 0.50"),
    ({"tipo": "sin_corte", "hoja": {**HOJA, "preset": "personalizada", "ancho_mm": 200,
                                    "alto_mm": 305, "margen_mm": 0}},
     "Solo impresión · 20.0 × 30.5 cm · margen 0.00"),
    ({"tipo": "con_corte", "hoja": HOJA, "plantilla": "t", "separacion_mm": 3},
     "Tabloide con corte · sep. 0.30"),
    ({"tipo": "con_corte", "hoja": HOJA, "plantilla": "r", "separacion_mm": 3},
     "Rollo 30 × 127 cm · sep. 0.30"),
    # Sin la lista de plantillas todavía no se sabe el tamaño.
    ({"tipo": "con_corte", "hoja": HOJA, "plantilla": "otra", "separacion_mm": 0},
     "Con corte · sep. 0.00"),
])
def test_resumen_del_paso_hoja(estado, esperado):
    lista = [{"slug": "t", "hoja_fisica": "tabloide", "valida": True}, ROLLO]
    assert _pantalla("m.resumenHoja(d.e, d.l)", e=estado, l=lista) == esperado


ROLLO = {"slug": "r", "nombre": "Rollo", "hoja_fisica": "personalizada", "valida": True,
         "hoja_ancho_mm": 300, "hoja_alto_mm": 1270}


@con_node
@pytest.mark.parametrize("plantilla, esperado", [
    (ROLLO, {"titulo": "Rollo", "detalle": "30 × 127 cm"}),
    ({**ROLLO, "nombre": "Tiras", "hoja_ancho_mm": 505.5, "hoja_alto_mm": 2000},
     {"titulo": "Tiras", "detalle": "50.5 × 200 cm"}),
    ({"nombre": "Mi plantilla", "hoja_fisica": "carta"},
     {"titulo": "Carta con corte", "detalle": "Mi plantilla"}),
])
def test_como_se_nombra_cada_plantilla(plantilla, esperado):
    assert _pantalla("m.nombrePlantilla(d.p)", p=plantilla) == esperado


@con_node
@pytest.mark.parametrize("tipo, plantilla, sin_lista, aviso", [
    ("sin_corte", None, True, False),
    ("con_corte", None, False, True),
    ("con_corte", "t", False, False),
    ("con_corte", "t", True, True),  # no se pudieron cargar las plantillas
])
def test_cuando_el_paso_hoja_tiene_un_aviso(tipo, plantilla, sin_lista, aviso):
    estado = {"tipo": tipo, "plantilla": plantilla}
    assert _pantalla("m.hojaConAviso(d.e, d.s)", e=estado, s=sin_lista) is aviso


@con_node
@pytest.mark.parametrize("habia, tarjetas, aviso, plegada", [
    (0, 1, False, True),   # el primer diseño pliega el paso
    (0, 3, False, True),
    (0, 1, True, False),   # con un aviso pendiente sigue abierto
    (1, 2, False, False),  # los siguientes no lo vuelven a plegar
    (0, 0, False, False),
])
def test_se_pliega_al_agregar_el_primer_diseno(habia, tarjetas, aviso, plegada):
    estado = {"disenos": [{}] * tarjetas, "hojaPlegada": False}
    guion = "(m.plegarAlAgregar(d.e, d.h, d.a), d.e.hojaPlegada)"
    assert _pantalla(guion, e=estado, h=habia, a=aviso) is plegada


def test_el_plegado_no_se_guarda_con_el_trabajo(cliente, usuario):  # noqa: F811
    cuerpo = _con_corte(_tarjeta(_temporal(cliente)), None)
    cuerpo["estado"].update(tipo="sin_corte", hojaPlegada=True)
    cuerpo["calculo"].update(tipo="sin_corte")
    respuesta = cliente.post("/stickers/api/trabajos", json=cuerpo)
    assert respuesta.status_code in (200, 201), respuesta.get_json()
    guardado = _abrir(cliente, respuesta.get_json()["trabajo"]["id"]).get_json()["estado"]
    assert "hojaPlegada" not in guardado


# --- Textos ----------------------------------------------------------------------

def test_la_pantalla_no_nombra_el_programa_de_corte():
    archivos = [RAIZ / "templates" / "stickers" / "index.html",
                *(RAIZ / "static" / "stickers").glob("*.js")]
    for archivo in archivos:
        assert "signmaster" not in archivo.read_text(encoding="utf-8").lower(), archivo.name


def test_los_errores_de_plantilla_tampoco_lo_nombran(tmp_path):
    carta = (RAIZ / "tests" / "fixtures" / "plantilla_carta.pdf").read_bytes()
    error = plantillas.guardar_plantilla(tmp_path, carta, "Carta", "carta")["error"]
    assert "programa del plotter" in error and "signmaster" not in error.lower()
    with pytest.raises(ValueError, match=r"^Se encontraron 0 marcas; se esperaban 8 en las esquinas\.$"):
        plantillas._detectar_marcas(type("Vacia", (), {"get_drawings": lambda self: []})())


def test_textos_de_los_pasos_1_y_2():
    pagina = (RAIZ / "templates" / "stickers" / "index.html").read_text(encoding="utf-8")
    for texto in (
        "Se imprime y luego el plotter corta el contorno",
        "Solo se imprime; sin corte en plotter", "Administrar plantillas",
        "Zona sin imprimir en la orilla de la hoja", "Espacio entre stickers",
        'data-bs-title="Vertical"', 'data-bs-title="Horizontal"',
    ):
        assert texto in pagina, texto
    for quitado in ("Marcas (avanzado)", "sel-plantilla", 'data-caso="marcas"'):
        assert quitado not in pagina, quitado
