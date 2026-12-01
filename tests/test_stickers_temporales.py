"""Imágenes temporales: agregar al trabajo, último uso, limpieza y faltantes."""

import io
import os
import time
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from servicios.stickers import biblioteca, limites

from test_stickers_api import _solicitud, _subir, app, bitacora, cliente  # noqa: F401


HORA = 3600


def _png(ancho=600, alto=300, color=(200, 30, 30, 255), figuras=1) -> bytes:
    imagen = Image.new("RGBA", (ancho, alto), (0, 0, 0, 0))
    lienzo = ImageDraw.Draw(imagen)
    paso = ancho // figuras
    for n in range(figuras):
        lienzo.rectangle((n * paso + 20, 20, (n + 1) * paso - 21, alto - 21), fill=color)
    salida = io.BytesIO()
    imagen.save(salida, "PNG", dpi=(254, 254))
    return salida.getvalue()


def _soltar(cliente, *archivos):
    archivos = archivos or ((_png(), "foto.png"),)
    return cliente.post(
        "/stickers/api/temporales", content_type="multipart/form-data",
        data={"archivos": [(io.BytesIO(datos), nombre) for datos, nombre in archivos]},
    )


def _temporal(cliente, **opciones):
    return _soltar(cliente, (_png(**opciones), "foto.png")).get_json()["agregados"][0]


def _carpeta(app) -> Path:  # noqa: F811
    return Path(app.instance_path) / "acomodo" / "temporales"


def _envejecer(carpeta: Path, patron="*", horas=30):
    instante = time.time() - horas * HORA
    for archivo in carpeta.glob(patron):
        os.utime(archivo, (instante, instante))


def _horas_sin_uso(carpeta: Path, id_diseno: str) -> float:
    return (time.time() - (carpeta / f"{id_diseno}.json").stat().st_mtime) / HORA


def _diseno(id_diseno, **cambios):
    return {"id": id_diseno, "ancho_mm": 50, "alto_mm": 25, "cantidad": 2,
            "forma": "rectangulo", "temporal": True, "nombre": "foto.png", **cambios}


def _trabajo(*disenos, **cambios):
    return {**_solicitud("x"), "disenos": list(disenos), **cambios}


def _calcular(cliente, *disenos):
    return cliente.post("/stickers/api/calcular", json=_trabajo(*disenos))


# --- Agregar -----------------------------------------------------------------

def test_lo_soltado_es_temporal_y_no_entra_en_la_biblioteca(cliente, app):  # noqa: F811
    pdf = io.BytesIO()
    Image.new("RGB", (200, 100), (0, 90, 0)).save(pdf, "PDF")
    datos = _soltar(cliente, (_png(), "a.png"), (pdf.getvalue(), "b.pdf"),
                    (b"nada", "c.txt")).get_json()
    assert [d["nombre"] for d in datos["agregados"]] == ["a.png", "b.pdf"]
    assert all(d["temporal"] for d in datos["agregados"])
    assert datos["errores"][0]["nombre"] == "c.txt"
    assert cliente.get("/stickers/api/biblioteca").get_json()["disenos"] == []
    for diseno in datos["agregados"]:
        assert (_carpeta(app) / f"{diseno['id']}.png").is_file()
        assert cliente.get(diseno["url_mini"]).status_code == 200


def test_el_mismo_archivo_dos_veces_son_dos_temporales(cliente):  # noqa: F811
    assert _temporal(cliente)["id"] != _temporal(cliente)["id"]


def test_temporales_con_los_mismos_limites(cliente, app):  # noqa: F811
    grande = b"\x89PNG\r\n\x1a\n" + bytes(51 * limites.MB - 8)
    errores = _soltar(cliente, (grande, "grande.png")).get_json()["errores"]
    assert errores[0]["error"] == "«grande.png» pesa 51.0 MB; el límite es 50.0 MB."
    # El envío admite más que el límite general de la aplicación.
    app.config["MAX_CONTENT_LENGTH"] = 2000
    assert _soltar(cliente).status_code == 200


def test_guardar_en_biblioteca_una_imagen_soltada(cliente):  # noqa: F811
    temporal = _temporal(cliente)
    guardado = cliente.post(f"/stickers/api/temporales/{temporal['id']}/guardar").get_json()
    assert guardado["diseno"]["id"] == temporal["id"] and not guardado["diseno"]["temporal"]
    assert [d["id"] for d in cliente.get("/stickers/api/biblioteca").get_json()["disenos"]] == [
        temporal["id"]]


# --- Último uso ---------------------------------------------------------------

def _usos():
    def solicitud(tipo):
        return lambda c, d: c.post(f"/stickers/api/{tipo}", json=_trabajo(_diseno(d["id"])))

    return {
        "calcular": solicitud("calcular"),
        "exportar": solicitud("exportar/impresion"),
        "abrir": lambda c, d: c.post("/stickers/api/temporales/consultar", json={"ids": [d["id"]]}),
        "miniatura": lambda c, d: c.get(d["url_mini"]),
        "vista": lambda c, d: c.get(f"/stickers/api/biblioteca/{d['id']}/vista"),
        "separar": lambda c, d: c.post(
            f"/stickers/api/disenos/{d['id']}/separar",
            json={"ancho_mm": 62, "alto_mm": 30, "ajuste_mm": 1}),
    }


@pytest.mark.parametrize("nombre", list(_usos()))
def test_cada_uso_renueva_las_24_horas(cliente, app, nombre):  # noqa: F811
    diseno = _temporal(cliente, figuras=2)
    _envejecer(_carpeta(app))
    assert _usos()[nombre](cliente, diseno).status_code == 200
    assert _horas_sin_uso(_carpeta(app), diseno["id"]) < 0.1


def test_usar_ignora_lo_que_no_es_temporal(tmp_path):
    biblioteca.usar_temporales(tmp_path, ["no-existe", "0" * 32])


# --- Limpieza -----------------------------------------------------------------

def test_se_borra_a_las_24_horas_sin_uso(cliente, app):  # noqa: F811
    carpeta = _carpeta(app)
    vieja, reciente = _temporal(cliente), _temporal(cliente)
    logo = _subir(cliente).get_json()["agregados"][0]
    _envejecer(carpeta, f"{vieja['id']}*", horas=25)
    _envejecer(carpeta, f"{reciente['id']}*", horas=23)
    assert biblioteca.limpiar_temporales(carpeta) == [vieja["id"]]
    assert list(carpeta.glob(f"{vieja['id']}*")) == []
    assert len(list(carpeta.glob(f"{reciente['id']}*"))) == 5
    assert cliente.get(logo["url_mini"]).status_code == 200  # la biblioteca no se toca


def test_cuenta_el_ultimo_uso_y_no_la_creacion(cliente, app):  # noqa: F811
    diseno = _temporal(cliente)
    _envejecer(_carpeta(app), horas=100)
    _calcular(cliente, _diseno(diseno["id"]))
    assert biblioteca.limpiar_temporales(_carpeta(app)) == []
    # 25 horas después de ese uso, sí.
    assert biblioteca.limpiar_temporales(_carpeta(app), time.time() + 25 * HORA) == [diseno["id"]]


def test_las_de_un_trabajo_guardado_no_se_borran(cliente, app):  # noqa: F811
    carpeta = _carpeta(app)
    diseno = _temporal(cliente)
    biblioteca.marcar_trabajo(carpeta, diseno["id"], "t1")
    biblioteca.marcar_trabajo(carpeta, diseno["id"], "t2")
    _envejecer(carpeta, horas=500)
    assert biblioteca.limpiar_temporales(carpeta) == []
    # Tampoco al deshacer una separación.
    cliente.post("/stickers/api/temporales/descartar", json={"ids": [diseno["id"]]})
    assert (carpeta / f"{diseno['id']}.png").is_file()
    biblioteca.liberar_trabajo(carpeta, diseno["id"], "t1")
    _envejecer(carpeta, horas=500)
    assert biblioteca.limpiar_temporales(carpeta) == []
    biblioteca.liberar_trabajo(carpeta, diseno["id"], "t2")
    _envejecer(carpeta, horas=500)
    assert biblioteca.limpiar_temporales(carpeta) == [diseno["id"]]


def test_archivos_sueltos(tmp_path):
    viejo = tmp_path / ("a" * 32 + "_vista.png")
    resto = tmp_path / "subida.tmp"
    nuevo = tmp_path / ("b" * 32 + ".png")  # una subida en curso aún sin ficha
    for archivo in (viejo, resto, nuevo):
        archivo.write_bytes(b"x")
    _envejecer(tmp_path, viejo.name)
    _envejecer(tmp_path, resto.name)
    biblioteca.limpiar_temporales(tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == [nuevo.name]


def test_ficha_danada_antigua_se_borra(tmp_path):
    (tmp_path / ("c" * 32 + ".json")).write_text("{roto")
    _envejecer(tmp_path)
    assert biblioteca.limpiar_temporales(tmp_path) == ["c" * 32]
    assert list(tmp_path.iterdir()) == []


def test_sin_carpeta_no_falla(tmp_path):
    assert biblioteca.limpiar_temporales(tmp_path / "no-existe") == []


def test_api_limpiar(cliente, app):  # noqa: F811
    _temporal(cliente)
    _envejecer(_carpeta(app))
    assert cliente.post("/stickers/api/temporales/limpiar").get_json() == {
        "success": True, "borradas": 1}


# --- Temporales que ya no existen ----------------------------------------------

@pytest.fixture
def con_faltante(cliente):  # noqa: F811
    presente, borrada = _temporal(cliente), _temporal(cliente)
    cliente.post("/stickers/api/temporales/descartar", json={"ids": [borrada["id"]]})
    return [_diseno(presente["id"]), _diseno(borrada["id"], nombre="copo.png")]


AVISO = ("No se puede imprimir ni exportar: falta la imagen de la tarjeta 2, "
         "«copo.png». Reemplázala o quítala.")


def test_el_calculo_sigue_sin_la_que_falta(cliente, con_faltante):  # noqa: F811
    datos = _calcular(cliente, *con_faltante).get_json()
    assert datos["success"] and datos["total"] == 2
    assert datos["faltantes"] == [con_faltante[1]["id"]]
    assert datos["bloqueo"] == AVISO
    assert list(datos["disenos"]) == [con_faltante[0]["id"]]


def test_si_faltan_todas_el_calculo_queda_vacio(cliente, con_faltante):  # noqa: F811
    datos = _calcular(cliente, con_faltante[1]).get_json()
    assert datos["success"] and datos["total"] == 0 and datos["vistas"] == []
    assert datos["faltantes"] == [con_faltante[1]["id"]]


def test_sin_faltantes_no_hay_bloqueo(cliente, con_faltante):  # noqa: F811
    datos = _calcular(cliente, con_faltante[0]).get_json()
    assert datos["faltantes"] == [] and datos["bloqueo"] is None


@pytest.mark.parametrize("ruta", ["exportar/impresion", "exportar/corte?grupo=0", "signcut"])
def test_no_se_exporta_un_pedido_incompleto(cliente, app, tmp_path, con_faltante, ruta):  # noqa: F811
    app.config["CARPETA_SIGNCUT"] = str(tmp_path)
    respuesta = cliente.post(f"/stickers/api/{ruta}", json=_trabajo(*con_faltante))
    assert respuesta.status_code == 400
    assert respuesta.get_json()["error"] == AVISO
    assert list(tmp_path.glob("*.pdf")) == []


def test_el_aviso_nombra_varias_tarjetas(cliente):  # noqa: F811
    faltan = [_diseno(f"{n}" * 32, nombre=f"f{n}.png") for n in range(1, 8)]
    datos = _calcular(cliente, *faltan).get_json()
    assert "las tarjetas 1 «f1.png», 2 «f2.png»" in datos["bloqueo"]
    assert "5 «f5.png» y 2 más" in datos["bloqueo"]
    dos = _calcular(cliente, *faltan[:2]).get_json()["bloqueo"]
    assert "las tarjetas 1 «f1.png» y 2 «f2.png»" in dos


def test_un_diseno_de_biblioteca_inexistente_tambien_se_marca_como_faltante(cliente):  # noqa: F811
    datos = _calcular(cliente, _diseno("0" * 32, temporal=False)).get_json()
    assert datos["success"] and datos["faltantes"] == ["0" * 32] and datos["bloqueo"]


def test_un_identificador_mal_formado_sigue_siendo_error(cliente):  # noqa: F811
    respuesta = _calcular(cliente, _diseno("no-existe"))
    assert respuesta.status_code == 400
    assert "disenos[0].id" in respuesta.get_json()["error"]


@pytest.mark.parametrize("forma, candado, alto_esperado", [
    ("rectangulo", True, 25),   # rectángulo: medidas exactas, Cubrir recorta
    ("silueta", False, 25),     # silueta sin candado: libre
    ("silueta", True, None),    # silueta con candado: la otra medida se calcula
])
def test_reemplazo_con_otra_proporcion(cliente, forma, candado, alto_esperado):  # noqa: F811
    cuadrada = _temporal(cliente, ancho=300, alto=300)
    tarjeta = _diseno(cuadrada["id"], forma=forma, candado=candado, ancla="ancho", ajuste_mm=1)
    datos = _calcular(cliente, tarjeta).get_json()
    colocacion = datos["pliegos"][0]["colocaciones"][0]
    assert colocacion["ancho_mm"] == 50
    assert colocacion["alto_mm"] == pytest.approx(alto_esperado or 50, abs=0.2)
