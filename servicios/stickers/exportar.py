from __future__ import annotations

import io
import zlib
from dataclasses import dataclass

import pymupdf
from PIL import Image
from reportlab.lib.colors import HexColor
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from . import imagenes
from .contorno import UMBRAL_ALFA
from .disenos import MM_POR_PULGADA, InfoDiseno, ModoColocacion, Ubicacion, colocar
from .geometria import FormaSticker, Hoja, Marcas, ResultadoAcomodo, posiciones_marcas
from .trazos import obtener_trazo, trazo_fondo, trazo_recorte


DPI_MAXIMO = 300.0
PIXELES_COMPLETOS = 60_000_000  # hasta aquí el original se procesa entero en memoria
PIXELES_POR_FRANJAS = 25_000_000  # un original mayor que salga así de grande va por franjas
GROSOR_GUIA_PT = 0.25


@dataclass
class Ajuste:
    modo: ModoColocacion = "cubrir"
    sangrado_mm: float = 1.5
    padding_mm: float = 2.0
    radio_esquina_mm: float = 0.0
    color_fondo: str | None = None
    ajuste_mm: float = 0.0  # ajuste de corte: positivo hacia afuera, negativo hacia adentro
    umbral_alfa: int = UMBRAL_ALFA
    rellenar_huecos: bool = True
    candado: bool = False
    ancla: str | None = None  # silueta con candado: medida que manda (ver calcular_silueta)


def ubicar(
    info: InfoDiseno, ancho_mm: float, alto_mm: float, forma: FormaSticker, ajuste: Ajuste
) -> Ubicacion:
    """colocar() con los ajustes de un diseño."""
    return colocar(
        info, ancho_mm, alto_mm, forma, ajuste.modo, ajuste.ajuste_mm, ajuste.padding_mm,
        ajuste.umbral_alfa, ajuste.rellenar_huecos, ajuste.candado, ajuste.ancla,
    )


def _tamano_impreso(info: InfoDiseno, ancho_mm: float) -> tuple[int, int]:
    """Píxeles con los que se incrusta: los del original o menos, a 300 dpi."""
    if info.ancho_px / (ancho_mm / MM_POR_PULGADA) <= DPI_MAXIMO:
        return info.ancho_px, info.alto_px
    ancho_px = max(1, round(ancho_mm / MM_POR_PULGADA * DPI_MAXIMO))
    return ancho_px, max(1, round(info.alto_px * ancho_px / info.ancho_px))


def _es_jpg(info: InfoDiseno) -> bool:
    return info.ruta.lower().endswith(".jpg")


def _png_en_memoria(imagen: Image.Image) -> ImageReader:
    salida = io.BytesIO()
    imagen.save(salida, "PNG")
    salida.seek(0)
    return ImageReader(salida)


def _rgba(imagen: Image.Image) -> Image.Image:
    return imagen if imagen.mode == "RGBA" else imagen.convert("RGBA")


def _reducir_a_300(info: InfoDiseno, ancho_mm: float) -> ImageReader | str:
    """Imagen que se incrusta en el PDF; el archivo original no se modifica."""
    tamano = _tamano_impreso(info, ancho_mm)
    if tamano == (info.ancho_px, info.alto_px):
        if _es_jpg(info):
            return info.ruta  # reportlab incrusta el JPG sin decodificarlo
        with Image.open(info.ruta) as imagen:
            if imagen.mode == "RGBA":
                return info.ruta
            # reportlab pierde la transparencia de paletas y similares.
            return _png_en_memoria(_rgba(imagen))
    if info.ancho_px * info.alto_px > PIXELES_COMPLETOS:
        return _png_en_memoria(imagenes.reducida(info.ruta, tamano))
    with Image.open(info.ruta) as imagen:
        if not _es_jpg(info):
            imagen = _rgba(imagen)
        return _png_en_memoria(imagen.resize(tamano, Image.LANCZOS))


def _va_por_franjas(info: InfoDiseno, tamano: tuple[int, int]) -> bool:
    if info.ancho_px * info.alto_px <= PIXELES_COMPLETOS:
        return False
    if _es_jpg(info) and tamano == (info.ancho_px, info.alto_px):
        return False
    return tamano[0] * tamano[1] > PIXELES_POR_FRANJAS


def _marcador(numero: int) -> ImageReader:
    """Imagen de 2 × 2 que reserva el lugar de una grande; su color la identifica."""
    return _png_en_memoria(
        Image.new("RGBA", (2, 2), (254, numero >> 8, numero & 255, 128))
    )


def _sustituir(documento, xref: int, datos: bytes, tamano: tuple[int, int]) -> None:
    documento.update_stream(xref, datos, compress=False)
    documento.xref_set_key(xref, "Filter", "/FlateDecode")
    documento.xref_set_key(xref, "DecodeParms", "null")
    documento.xref_set_key(xref, "Width", str(tamano[0]))
    documento.xref_set_key(xref, "Height", str(tamano[1]))


def _comprimir_por_franjas(ruta: str, tamano: tuple[int, int]) -> tuple[bytes, bytes]:
    """Color y transparencia comprimidos, como los guarda un PDF."""
    compresores = (zlib.compressobj(6), zlib.compressobj(6))
    partes: tuple[list[bytes], list[bytes]] = ([], [])
    for bloque in imagenes.reducida_por_franjas(ruta, tamano):
        canales = (bloque[:, :, :3], bloque[:, :, 3])
        for compresor, parte, canal in zip(compresores, partes, canales):
            parte.append(compresor.compress(canal.tobytes()))
    for compresor, parte in zip(compresores, partes):
        parte.append(compresor.flush())
    return b"".join(partes[0]), b"".join(partes[1])


def _incrustar_por_franjas(pdf: bytes, pendientes: dict[int, tuple[str, tuple[int, int]]]) -> bytes:
    """Cambia cada marcador por su imagen sin tenerla nunca completa en memoria."""
    hechos: set[int] = set()
    with pymupdf.open(stream=pdf, filetype="pdf") as documento:
        for pagina in documento:
            for xref, mascara, ancho, alto, *_ in pagina.get_images(full=True):
                if (ancho, alto) != (2, 2) or not mascara:
                    continue
                muestra = pymupdf.Pixmap(documento, xref).samples
                numero = muestra[1] << 8 | muestra[2]
                if muestra[0] != 254 or numero not in pendientes or numero in hechos:
                    continue
                ruta, tamano = pendientes[numero]
                color, alfa = _comprimir_por_franjas(ruta, tamano)
                _sustituir(documento, xref, color, tamano)
                _sustituir(documento, mascara, alfa, tamano)
                hechos.add(numero)
        if len(hechos) != len(pendientes):
            raise ValueError("No se pudieron incrustar todas las imágenes en el PDF.")
        return documento.tobytes(garbage=1)


def _ruta_pdf(lienzo: canvas.Canvas, trazo: list[tuple], alto_hoja: float):
    ruta = lienzo.beginPath()
    for comando in trazo:
        tipo = comando[0]
        if tipo == "M":
            ruta.moveTo(comando[1] * mm, (alto_hoja - comando[2]) * mm)
        elif tipo == "L":
            ruta.lineTo(comando[1] * mm, (alto_hoja - comando[2]) * mm)
        elif tipo == "C":
            x1, y1, x2, y2, x, y = comando[1:]
            ruta.curveTo(
                x1 * mm, (alto_hoja - y1) * mm,
                x2 * mm, (alto_hoja - y2) * mm,
                x * mm, (alto_hoja - y) * mm,
            )
        elif tipo == "Z":
            ruta.close()
    return ruta


def generar_pdf_impresion(
    hoja: Hoja,
    marcas: Marcas,
    resultado: ResultadoAcomodo,
    disenos: dict[str, InfoDiseno],
    ajustes: dict[str, Ajuste],
    guia_corte: bool = False,
    comprimir: bool = True,
) -> bytes:
    alto_hoja = hoja.alto_mm
    rect_marcas = posiciones_marcas(hoja, marcas)

    # Primero se ubican todas las colocaciones para reducir cada imagen una sola vez,
    # al tamaño más grande con el que se imprime.
    ubicaciones = []
    ancho_maximo: dict[str, float] = {}
    for pliego in resultado.pliegos:
        ubic_pliego = []
        for col in pliego.colocaciones:
            id_diseno = str(col.id_diseno)
            info = disenos.get(id_diseno)
            if info is None:
                raise ValueError(f"Falta el diseño {id_diseno!r}.")
            ajuste = ajustes.get(id_diseno) or Ajuste()
            ubic = ubicar(info, col.ancho_mm, col.alto_mm, col.forma, ajuste)
            ancho_maximo[id_diseno] = max(ancho_maximo.get(id_diseno, 0.0), ubic.ancho)
            ubic_pliego.append((col, info, ajuste, ubic))
        ubicaciones.append(ubic_pliego)

    mayor = max((disenos[i].ancho_px * disenos[i].alto_px for i in ancho_maximo), default=0)
    with imagenes.exclusiva(mayor):
        return _dibujar_pdf(
            hoja, resultado, disenos, ubicaciones, ancho_maximo, rect_marcas,
            guia_corte, comprimir,
        )


def _dibujar_pdf(
    hoja, resultado, disenos, ubicaciones, ancho_maximo, rect_marcas, guia_corte, comprimir
) -> bytes:
    alto_hoja = hoja.alto_mm
    fuentes: dict[str, ImageReader | str] = {}
    por_franjas: dict[int, tuple[str, tuple[int, int]]] = {}
    for id_diseno, ancho in ancho_maximo.items():
        info = disenos[id_diseno]
        tamano = _tamano_impreso(info, ancho)
        if _va_por_franjas(info, tamano):
            numero = len(por_franjas)
            por_franjas[numero] = (info.ruta, tamano)
            fuentes[id_diseno] = _marcador(numero)
        else:
            fuentes[id_diseno] = _reducir_a_300(info, ancho)

    salida = io.BytesIO()
    lienzo = canvas.Canvas(
        salida,
        pagesize=(hoja.ancho_mm * mm, hoja.alto_mm * mm),
        pageCompression=1 if comprimir else 0,
    )
    lienzo.setTitle("Acomodo de stickers - impresión")

    for ubic_pliego in ubicaciones:
        for col, info, ajuste, ubic in ubic_pliego:
            lienzo.saveState()
            if ajuste.color_fondo:
                fondo = trazo_fondo(col, ajuste, info)
                lienzo.setFillColor(HexColor(ajuste.color_fondo))
                lienzo.drawPath(_ruta_pdf(lienzo, fondo, alto_hoja), stroke=0, fill=1)
            recorte = trazo_recorte(col, ajuste, info)
            lienzo.clipPath(_ruta_pdf(lienzo, recorte, alto_hoja), stroke=0, fill=0)
            x = col.x_mm + ubic.x
            y = col.y_mm + ubic.y
            lienzo.drawImage(
                fuentes[str(col.id_diseno)],
                x * mm,
                (alto_hoja - y - ubic.alto) * mm,
                width=ubic.ancho * mm,
                height=ubic.alto * mm,
                mask="auto",
            )
            lienzo.restoreState()

        if guia_corte:
            lienzo.saveState()
            lienzo.setStrokeGray(0.5)
            lienzo.setLineWidth(GROSOR_GUIA_PT)
            for col, info, ajuste, _ubic in ubic_pliego:
                trazo = obtener_trazo(col, ajuste, info, 0.0)
                lienzo.drawPath(_ruta_pdf(lienzo, trazo, alto_hoja), stroke=1, fill=0)
            lienzo.restoreState()

        if rect_marcas:
            lienzo.saveState()
            lienzo.setFillColorRGB(0, 0, 0)
            for x, y, ancho, alto in rect_marcas:
                lienzo.rect(x * mm, (alto_hoja - y - alto) * mm, ancho * mm, alto * mm,
                            stroke=0, fill=1)
            lienzo.restoreState()

        lienzo.showPage()

    if not resultado.pliegos:
        lienzo.showPage()
    lienzo.save()
    if por_franjas:
        return _incrustar_por_franjas(salida.getvalue(), por_franjas)
    return salida.getvalue()
