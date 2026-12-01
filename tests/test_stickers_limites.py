"""Límites de carga e imágenes grandes (con libvips y con Pillow)."""

import io

import numpy as np
import pymupdf
import pytest
from PIL import Image, ImageDraw
from reportlab.pdfgen import canvas

from servicios.stickers import disenos, exportar, imagenes, limites
from servicios.stickers.contorno import calcular_silueta, tamano_de_trabajo
from servicios.stickers.disenos import cargar_diseno
from servicios.stickers.exportar import Ajuste, generar_pdf_impresion
from servicios.stickers.geometria import Hoja, Marcas, Sticker, acomodar
from servicios.stickers.separar import separar_figuras

from test_stickers_api import _solicitud, _subir, app, bitacora, cliente  # noqa: F401


@pytest.fixture(params=["libvips", "pillow"])
def motor(request, monkeypatch):
    if request.param == "pillow":
        monkeypatch.setattr(imagenes, "pyvips", None)
    elif imagenes.pyvips is None:
        pytest.skip("pyvips no está instalado")
    return request.param


def _bytes(imagen, formato="PNG", **opciones) -> bytes:
    salida = io.BytesIO()
    imagen.save(salida, formato, **opciones)
    return salida.getvalue()


def _dos_cuadros(ancho=4000, alto=2000):
    """Dos cuadros con degradado, separados, sobre fondo transparente."""
    pixeles = np.zeros((alto, ancho, 4), np.uint8)
    degradado = (np.arange(alto // 2) % 256).astype(np.uint8)
    for x0, canal in ((ancho // 10, 0), (ancho * 6 // 10, 1)):
        cuadro = pixeles[alto // 4:alto // 4 + alto // 2, x0:x0 + ancho * 3 // 10]
        cuadro[..., canal] = degradado[:, None]
        cuadro[..., 3] = 255
    return Image.fromarray(pixeles)


def _ruido(lado=800) -> bytes:
    """PNG que casi no se comprime: unos 2.5 MB."""
    azar = np.random.default_rng(1).integers(0, 255, (lado, lado, 4), np.uint8)
    azar[..., 3] = 255
    return _bytes(Image.fromarray(azar))


# --- Límites -----------------------------------------------------------------

def test_valores_de_los_limites():
    assert limites.MAX_BYTES_ARCHIVO == 50 * 1024 * 1024
    assert limites.MAX_BYTES_PETICION == 200 * 1024 * 1024
    assert (limites.MAX_MEGAPIXELES, limites.MAX_MEGAPIXELES_SIN_VIPS) == (300, 100)
    assert Image.MAX_IMAGE_PIXELS == 300_000_000


def test_mensaje_de_peso(tmp_path):
    with pytest.raises(ValueError) as error:
        cargar_diseno(b"x" * (3 * limites.MB), "foto.png", tmp_path, max_bytes=2 * limites.MB)
    assert str(error.value) == "«foto.png» pesa 3.0 MB; el límite es 2.0 MB."


@pytest.mark.parametrize("megapixeles, pasa", [(300, True), (300.1, False)])
def test_limite_de_megapixeles(megapixeles, pasa):
    if imagenes.pyvips is None:
        pytest.skip("pyvips no está instalado")
    ancho = int(megapixeles * 1000)
    if pasa:
        disenos._revisar_pixeles("x.png", ancho, 1000)
        return
    with pytest.raises(ValueError, match="«x.png» tiene 301 megapíxeles; el máximo es 300."):
        disenos._revisar_pixeles("x.png", ancho, 1000)


def test_sin_pyvips_el_limite_es_100(monkeypatch):
    monkeypatch.setattr(imagenes, "pyvips", None)
    disenos._revisar_pixeles("x.png", 100_000, 1000)
    with pytest.raises(ValueError, match="el máximo es 100"):
        disenos._revisar_pixeles("x.png", 101_000, 1000)


def test_api_archivo_de_mas_de_50_mb(cliente):  # noqa: F811
    grande = b"\x89PNG\r\n\x1a\n" + bytes(51 * limites.MB - 8)
    datos = _subir(cliente, (grande, "grande.png")).get_json()
    assert datos["agregados"] == []
    assert datos["errores"] == [
        {"nombre": "grande.png", "error": "«grande.png» pesa 51.0 MB; el límite es 50.0 MB."}
    ]


def test_api_la_subida_supera_el_limite_general(cliente, app):  # noqa: F811
    app.config["MAX_CONTENT_LENGTH"] = limites.MB
    # Varias imágenes en un mismo envío.
    respuesta = _subir(cliente, (_ruido(), "a.png"), (_ruido(801), "b.png"))
    assert respuesta.status_code == 200, respuesta.get_json()
    assert len(respuesta.get_json()["agregados"]) == 2
    # El resto del módulo (y de la aplicación) conserva el límite general.
    otra = cliente.post(
        "/stickers/api/plantillas",
        data={"archivo": (io.BytesIO(bytes(2 * limites.MB)), "p.pdf"), "nombre": "p"},
        content_type="multipart/form-data",
    )
    assert otra.status_code == 413
    assert "el límite es 1.0 MB" in otra.get_json()["error"]


def test_api_envio_total_excedido(cliente, monkeypatch):  # noqa: F811
    monkeypatch.setattr(limites, "MAX_BYTES_PETICION", limites.MB)
    respuesta = _subir(cliente, (_ruido(), "a.png"))
    assert respuesta.status_code == 413
    assert respuesta.get_json()["error"].startswith("El envío pesa 2.")


def test_la_pantalla_conoce_el_limite():
    ruta = "templates/stickers/index.html"
    with open(ruta, encoding="utf-8") as plantilla:
        assert 'data-max-bytes="{{ max_bytes }}"' in plantilla.read()


# --- Carga: original intacto y derivados -------------------------------------

@pytest.mark.parametrize("formato, modo", [("PNG", "P"), ("PNG", "RGB"), ("JPEG", "RGB")])
def test_el_original_se_guarda_sin_cambios(tmp_path, motor, formato, modo):
    imagen = Image.new("RGB", (640, 480), (200, 10, 10)).convert(modo)
    datos = _bytes(imagen, formato)
    info = cargar_diseno(datos, "x", tmp_path)
    assert open(info.ruta, "rb").read() == datos
    assert (info.ancho_px, info.alto_px) == (640, 480)


@pytest.mark.parametrize("tamano, vista, mascara", [
    ((3000, 1500), (1200, 600), (3000, 1500)),
    ((10000, 500), (1200, 60), (8000, 400)),
    ((300, 200), (300, 200), (300, 200)),
])
def test_derivados(tmp_path, motor, tamano, vista, mascara):
    imagen = Image.new("RGBA", tamano, (0, 0, 0, 0))
    ImageDraw.Draw(imagen).rectangle((10, 20, tamano[0] - 31, tamano[1] - 41), fill=(1, 2, 3, 255))
    info = cargar_diseno(_bytes(imagen), "x.png", tmp_path)
    assert Image.open(imagenes.ruta_vista(info.ruta)).size == vista
    guardada = Image.open(imagenes.ruta_mascara(info.ruta))
    assert guardada.size == mascara and guardada.mode == "L"
    assert max(Image.open(tmp_path / f"{info.id}_mini.png").size) <= 300
    # La medición usa la imagen completa, no la reducida.
    assert info.contenido_px == (10, 20, tamano[0] - 30, tamano[1] - 40)


@pytest.mark.parametrize("formato", ["PNG", "JPEG"])
def test_archivo_cortado(tmp_path, motor, formato):
    datos = _bytes(Image.fromarray(np.frombuffer(
        np.random.default_rng(2).bytes(300 * 300 * 3), np.uint8).reshape(300, 300, 3)), formato)
    with pytest.raises(ValueError, match="dañada"):
        cargar_diseno(datos[: len(datos) // 2], "x", tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_api_vista_y_disenos_anteriores(cliente, app, tmp_path):  # noqa: F811
    logo = _subir(cliente, (_bytes(_dos_cuadros()), "logo.png")).get_json()["agregados"][0]
    carpeta = tmp_path / "instance" / "stickers_biblioteca"
    derivados = [carpeta / f"{logo['id']}_vista.png", carpeta / f"{logo['id']}_mascara.png"]
    # Un diseño guardado antes de este cambio no tiene vista ni máscara.
    for archivo in derivados:
        archivo.unlink()
    respuesta = cliente.get(f"/stickers/api/biblioteca/{logo['id']}/vista")
    assert respuesta.status_code == 200 and respuesta.cache_control.max_age == 86400
    assert Image.open(io.BytesIO(respuesta.data)).size == (1200, 600)
    datos = cliente.post("/stickers/api/calcular", json=_solicitud(
        logo["id"], diseno={"forma": "silueta", "ajuste_mm": 1, "cantidad": 1})).get_json()
    assert datos["success"] and datos["disenos"][logo["id"]]["figuras"] == 2
    assert all(archivo.is_file() for archivo in derivados)
    assert f"/biblioteca/{logo['id']}/vista" in datos["vistas"][0]["svg"]
    assert cliente.get("/stickers/api/biblioteca/" + "0" * 32 + "/vista").status_code == 404


# --- Silueta y separar con la máscara reducida -------------------------------

@pytest.mark.parametrize("ancho_mm, esperado", [
    (40, 1000), (200, 4000), (1000, 4000),  # nunca más que el original
])
def test_resolucion_de_trabajo(ancho_mm, esperado):
    # 0.05 mm por píxel, con un 25 % de holgura.
    ancho, alto = tamano_de_trabajo((4000, 2000), (0, 0, 4000, 2000), ancho_mm, ancho_mm / 2, 0, None)
    assert ancho == esperado and alto == esperado // 2


def test_la_mascara_limita_la_resolucion_de_trabajo(motor):
    lado = {"libvips": 8000, "pillow": 4000}[motor]
    assert tamano_de_trabajo(
        (14000, 14000), (0, 0, 14000, 14000), 1000, 1000, 0, "ancho"
    ) == (lado,) * 2


def test_la_silueta_no_abre_la_imagen_original(tmp_path, monkeypatch):
    info = cargar_diseno(_bytes(_dos_cuadros()), "x.png", tmp_path)

    def prohibido(*args, **kwargs):
        raise AssertionError("no debe leerse el original")

    monkeypatch.setattr(imagenes, "franjas", prohibido)
    silueta = calcular_silueta(info, 40, 14, 1)
    assert silueta.trabajo[0] < info.ancho_px  # máscara reducida
    assert silueta.figuras == 2
    # Dibujo de 3200 × 1000 px en 38 × 12 mm: cada cuadro mide 12 × 12 + borde.
    for ancho, alto in silueta.medidas_grupos:
        assert (ancho, alto) == pytest.approx((38 * 1200 / 3200 + 2, 14), abs=0.2)


def test_separar_forma_los_derivados_al_recortar(tmp_path, motor):
    """Son iguales a los que saldrían de volver a abrir cada figura."""
    info = cargar_diseno(_bytes(_dos_cuadros()), "x.png", tmp_path)
    for figura in separar_figuras(info, 40, 14, 1, 20, True):
        nuevo = cargar_diseno(figura.png, "figura.png", tmp_path)
        repetido = cargar_diseno(figura.png, "figura.png", tmp_path, derivado=figura.derivado)
        assert repetido.contenido_px == nuevo.contenido_px
        assert repetido.radio_px == pytest.approx(nuevo.radio_px)
        for ruta in (imagenes.ruta_vista, imagenes.ruta_mascara):
            a = np.asarray(Image.open(ruta(nuevo.ruta))).astype(int)
            b = np.asarray(Image.open(ruta(repetido.ruta))).astype(int)
            assert a.shape == b.shape and np.abs(a - b).max() <= 1


def test_separar_recorta_a_resolucion_completa(tmp_path, motor):
    original = _dos_cuadros()
    info = cargar_diseno(_bytes(original), "x.png", tmp_path)
    silueta = calcular_silueta(info, 40, 14, 1)
    assert silueta.trabajo[0] < info.ancho_px
    figuras = separar_figuras(info, 40, 14, 1, 20, True)
    pixeles = np.asarray(original)
    for figura, x0 in zip(figuras, (400, 2400)):
        recorte = np.asarray(Image.open(io.BytesIO(figura.png)))
        opacos = recorte[recorte[..., 3] > 0]
        cuadro = pixeles[500:1500, x0:x0 + 1200]
        # Todos los píxeles originales del cuadro, sin reducir ni alterar.
        assert len(opacos) == cuadro.shape[0] * cuadro.shape[1]
        filas, columnas = np.nonzero(recorte[..., 3])
        np.testing.assert_array_equal(
            recorte[filas.min():filas.max() + 1, columnas.min():columnas.max() + 1], cuadro
        )


# --- Motores y utilidades -----------------------------------------------------

def _formatos():
    base = Image.new("RGBA", (60, 700), (0, 0, 0, 0))
    ImageDraw.Draw(base).ellipse((5, 5, 54, 694), fill=(200, 100, 50, 255))
    paleta = base.convert("RGB").convert("P")
    return {
        "rgba": (_bytes(base), 0),
        "paleta": (_bytes(paleta, transparency=paleta.getpixel((0, 0))), 0),
        "rgb-transparente": (_bytes(base.convert("RGB"), transparency=(0, 0, 0)), 0),
        "gris": (_bytes(base.convert("L")), 0),
        "gris-alfa": (_bytes(base.convert("LA")), 0),
        "jpg": (_bytes(base.convert("RGB"), "JPEG", quality=95), 3),
    }


@pytest.mark.parametrize("nombre", list(_formatos()))
def test_las_franjas_dan_los_mismos_pixeles(tmp_path, motor, nombre):
    datos, tolerancia = _formatos()[nombre]
    ruta = tmp_path / ("x.jpg" if nombre == "jpg" else "x.png")
    ruta.write_bytes(datos)
    leidos = np.concatenate([f for _, f in imagenes.franjas(ruta)]).astype(int)
    esperado = np.asarray(Image.open(ruta).convert("RGBA")).astype(int)
    visibles = esperado[..., 3] > 0
    assert np.array_equal(leidos[..., 3], esperado[..., 3])
    assert np.abs(leidos - esperado)[visibles].max() <= tolerancia


def test_gris_de_16_bits(tmp_path, motor):
    Image.fromarray(np.full((20, 20), 30000, np.uint16)).save(tmp_path / "x.png")
    leidos = np.concatenate([f for _, f in imagenes.franjas(tmp_path / "x.png")])
    assert leidos[0, 0].tolist() == [117, 117, 117, 255]


@pytest.mark.parametrize("destino", [(300, 511), (999, 1699), (50, 85)])
def test_la_reduccion_por_franjas_no_deja_costuras(tmp_path, monkeypatch, destino):
    y, x = np.mgrid[0:1700, 0:1000]
    # Contenido sin saltos bruscos: una costura entre franjas destacaría.
    ondas = [127 + 120 * np.sin(x / 23), 127 + 120 * np.sin(y / 17), 127 + 120 * np.sin((x + y) / 31)]
    pixeles = np.dstack([*ondas, np.full(x.shape, 255)]).astype(np.uint8)
    Image.fromarray(pixeles).save(tmp_path / "x.png")
    franjas = imagenes.franjas
    monkeypatch.setattr(imagenes, "franjas", lambda ruta: franjas(ruta, 64))
    obtenida = np.asarray(imagenes.reducida(tmp_path / "x.png", destino)).astype(int)
    esperada = np.asarray(
        Image.open(tmp_path / "x.png").resize(destino, Image.Resampling.LANCZOS)
    ).astype(int)
    assert np.abs(obtenida - esperada).max() <= 2


def test_escritor_png():
    pixeles = np.random.default_rng(3).integers(0, 255, (700, 33, 4), np.uint8)
    escritor = imagenes.EscritorPNG(33, 703, icc=b"perfil")
    escritor.rellenar(2)
    for y in range(0, 700, 256):
        escritor.escribir(pixeles[y:y + 256])
    escritor.rellenar(1)
    imagen = Image.open(io.BytesIO(escritor.cerrar()))
    assert imagen.info["icc_profile"] == b"perfil"
    leido = np.asarray(imagen)
    np.testing.assert_array_equal(leido[2:702], pixeles)
    assert leido[:2].max() == 0 and leido[702].max() == 0


# --- PDF ----------------------------------------------------------------------

def _pixeles_pdf(pdf, dpi=100):
    with pymupdf.open(stream=pdf, filetype="pdf") as documento:
        mapa = documento[0].get_pixmap(dpi=dpi)
        return np.frombuffer(mapa.samples, np.uint8).astype(int)


@pytest.mark.parametrize("ancho_mm", [60, 190])  # con y sin reducción a 300 dpi
def test_pdf_por_franjas_se_ve_igual(tmp_path, monkeypatch, motor, ancho_mm):
    infos = {}
    for nombre, datos in (("a", _dos_cuadros(1600, 800)), ("b", _dos_cuadros(1500, 900))):
        info = cargar_diseno(_bytes(datos), f"{nombre}.png", tmp_path)
        infos[info.id] = info
    stickers = [Sticker(i.id, ancho_mm, ancho_mm / 2, 2, "rectangulo") for i in infos.values()]
    hoja = Hoja(215.9, 279.4)
    resultado = acomodar(hoja, Marcas(activas=False), stickers)
    ajustes = {i: Ajuste(ajuste_mm=-1.5, color_fondo="#00AA00") for i in infos}
    normal = generar_pdf_impresion(hoja, Marcas(activas=False), resultado, infos, ajustes)
    monkeypatch.setattr(exportar, "PIXELES_COMPLETOS", 1000)
    monkeypatch.setattr(exportar, "PIXELES_POR_FRANJAS", 1000)
    grande = generar_pdf_impresion(hoja, Marcas(activas=False), resultado, infos, ajustes)
    assert np.abs(_pixeles_pdf(grande) - _pixeles_pdf(normal)).mean() < 0.5
    with pymupdf.open(stream=grande, filetype="pdf") as documento:
        medidas = {(i["width"], i["height"]) for p in documento for i in p.get_image_info()}
    esperadas = {exportar._tamano_impreso(info, ancho_mm) for info in infos.values()}
    assert medidas and all(m != (2, 2) for m in medidas)
    assert len(medidas) == len(esperadas)


def test_pdf_nunca_amplia(tmp_path):
    info = cargar_diseno(_bytes(_dos_cuadros(400, 200)), "x.png", tmp_path)
    assert exportar._tamano_impreso(info, 500) == (400, 200)


def _pdf_diseno(ancho_pt, alto_pt) -> bytes:
    salida = io.BytesIO()
    lienzo = canvas.Canvas(salida, pagesize=(ancho_pt, alto_pt))
    lienzo.setFillColorRGB(0.8, 0.1, 0.1)
    lienzo.circle(ancho_pt / 2, alto_pt / 2, min(ancho_pt, alto_pt) / 2.2, stroke=0, fill=1)
    lienzo.drawString(10, 10, "PrintFlow")
    lienzo.save()
    return salida.getvalue()


def test_pdf_demasiado_grande_se_rechaza_antes_de_convertirlo(tmp_path, monkeypatch):
    monkeypatch.setattr(pymupdf.Page, "get_pixmap", lambda *a, **k: pytest.fail("no convertir"))
    with pytest.raises(ValueError, match="«lona.pdf» tiene .* megapíxeles"):
        cargar_diseno(_pdf_diseno(6000, 6000), "lona.pdf", tmp_path)  # 625 MP a 300 dpi


def test_pdf_grande_se_convierte_por_franjas(tmp_path, monkeypatch):
    datos = _pdf_diseno(413.3, 391.7)
    completo = cargar_diseno(datos, "a.pdf", tmp_path)
    monkeypatch.setattr(disenos, "PIXELES_PDF_COMPLETO", 0)
    por_franjas = cargar_diseno(datos, "b.pdf", tmp_path)
    a = np.asarray(Image.open(completo.ruta).convert("RGBA")).astype(int)
    b = np.asarray(Image.open(por_franjas.ruta).convert("RGBA")).astype(int)
    assert a.shape == b.shape
    assert np.abs(a - b).mean() < 0.05
    assert por_franjas.dpi == 300 and por_franjas.contenido_px == completo.contenido_px
