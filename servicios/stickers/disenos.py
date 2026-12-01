from __future__ import annotations

import io
import uuid
from dataclasses import dataclass
from math import ceil, hypot
from pathlib import Path
from typing import Literal

import numpy as np
from PIL import Image

from . import imagenes, limites
from .contorno import UMBRAL_ALFA as UMBRAL_SILUETA, calcular_silueta
from .geometria import FormaSticker


ModoColocacion = Literal["cubrir", "ajustar", "estirar"]

PIXELES_PDF_COMPLETO = 60_000_000  # un PDF mayor se convierte por franjas
ALTO_FRANJA_PDF = 512
UMBRAL_ALFA = 8
LADO_MINIATURA = 300
DPI_PDF = 300
DPI_MINIMO = 150.0
MM_POR_PULGADA = 25.4

_FIRMA_PNG = b"\x89PNG\r\n\x1a\n"
_FIRMA_JPG = b"\xff\xd8\xff"
_FIRMA_PDF = b"%PDF-"


@dataclass
class InfoDiseno:
    """Datos de un diseño guardado; las medidas de contenido están en píxeles."""

    id: str
    nombre: str
    ruta: str
    ancho_px: int
    alto_px: int
    tiene_alfa: bool
    dpi: float | None
    contenido_px: tuple[int, int, int, int]
    radio_px: float


@dataclass
class Ubicacion:
    """Rectángulo de la imagen completa relativo a la esquina de la caja de corte."""

    x: float
    y: float
    ancho: float
    alto: float
    dibujo: tuple[float, float] = (0.0, 0.0)  # ancho y alto del dibujo impreso


def _revisar_pixeles(nombre: str, ancho: int, alto: int) -> None:
    maximo = imagenes.max_megapixeles()
    if ancho * alto > maximo * 1_000_000:
        raise ValueError(
            f"«{nombre}» tiene {ceil(ancho * alto / 1_000_000)} megapíxeles; "
            f"el máximo es {maximo}."
        )


def _pdf_por_franjas(pagina, matriz, area) -> bytes:
    import fitz

    escritor = imagenes.EscritorPNG(area.width, area.height)
    escala = DPI_PDF / 72
    marco = pagina.rect
    for y in range(0, area.height, ALTO_FRANJA_PDF):
        alto = min(ALTO_FRANJA_PDF, area.height - y)
        recorte = fitz.Rect(
            marco.x0, marco.y0 + y / escala, marco.x1, marco.y0 + (y + alto) / escala
        )
        mapa = pagina.get_pixmap(matrix=matriz, clip=recorte, alpha=True)
        with Image.open(io.BytesIO(mapa.tobytes("png"))) as imagen:
            pixeles = np.asarray(imagen.convert("RGBA"))
        # El mapa puede traer una fila o columna de más por redondeo: se alinea a la página.
        franja = np.zeros((alto, area.width, 4), np.uint8)
        dy, dx = area.y0 + y - mapa.y, area.x0 - mapa.x
        origen = pixeles[max(0, dy):dy + alto, max(0, dx):dx + area.width]
        arriba, izquierda = max(0, -dy), max(0, -dx)
        franja[arriba:arriba + origen.shape[0], izquierda:izquierda + origen.shape[1]] = origen
        escritor.escribir(franja)
    return escritor.cerrar()


def _pdf_a_png(archivo_bytes: bytes, nombre: str) -> bytes:
    try:
        import fitz
    except ImportError:
        raise ValueError("No se pueden leer archivos PDF en este equipo.") from None
    try:
        with fitz.open(stream=archivo_bytes, filetype="pdf") as documento:
            if documento.page_count < 1:
                raise ValueError("El PDF no tiene páginas.")
            pagina = documento[0]
            matriz = fitz.Matrix(DPI_PDF / 72, DPI_PDF / 72)
            area = (pagina.rect * matriz).irect
            # Se revisa el tamaño antes de convertirlo en imagen.
            _revisar_pixeles(nombre, area.width, area.height)
            with imagenes.exclusiva(area.width * area.height):
                if area.width * area.height <= PIXELES_PDF_COMPLETO:
                    return pagina.get_pixmap(dpi=DPI_PDF, alpha=True).tobytes("png")
                return _pdf_por_franjas(pagina, matriz, area)
    except ValueError:
        raise
    except Exception:
        raise ValueError("El archivo PDF está dañado o no se puede leer.") from None


def _leer_dpi(imagen: Image.Image) -> float | None:
    dpi = imagen.info.get("dpi")
    if not dpi:
        return None
    valor = float(dpi[0] if isinstance(dpi, tuple) else dpi)
    return valor if valor > 1 else None


def _leer_encabezado(datos: bytes, nombre: str) -> tuple[int, int, bool, float | None]:
    """Ancho, alto, si declara transparencia y dpi, sin decodificar la imagen."""
    try:
        with Image.open(io.BytesIO(datos)) as imagen:
            ancho, alto = imagen.size
            transparente = "A" in imagen.getbands() or "transparency" in imagen.info
            return ancho, alto, transparente, _leer_dpi(imagen)
    except Image.DecompressionBombError:
        raise ValueError(
            f"«{nombre}» tiene demasiados megapíxeles; "
            f"el máximo es {imagenes.max_megapixeles()}."
        ) from None
    except Exception:
        raise ValueError(imagenes.ERROR_LECTURA) from None


def _medir_contenido(
    ancho: int, alto: int, extremos
) -> tuple[tuple[int, int, int, int], float]:
    """Caja visible y radio desde su centro; extremos es lo que devuelve imagenes.derivar."""
    if extremos is None:
        return (0, 0, ancho, alto), hypot(ancho, alto) / 2.0

    primeras, ultimas = extremos
    filas = np.flatnonzero(primeras >= 0)
    if filas.size == 0:
        raise ValueError("El diseño es completamente transparente.")
    izquierda = primeras[filas]
    derecha = ultimas[filas]
    x0, x1 = int(izquierda.min()), int(derecha.max()) + 1
    y0, y1 = int(filas[0]), int(filas[-1]) + 1
    ccx = (x0 + x1) / 2.0
    ccy = (y0 + y1) / 2.0

    # En cada fila el píxel más lejano del centro es el primero o el último opaco;
    # se mide hasta la esquina exterior de ese píxel.
    dx = np.maximum(np.abs(izquierda - ccx), np.abs(derecha + 1 - ccx))
    dy = np.maximum(np.abs(filas - ccy), np.abs(filas + 1 - ccy))
    radio = float(np.sqrt(dx * dx + dy * dy).max())
    return (x0, y0, x1, y1), radio


def cargar_diseno(
    archivo_bytes: bytes,
    nombre: str,
    carpeta: str | Path,
    max_bytes: int | None = limites.MAX_BYTES_ARCHIVO,
    derivado: imagenes.Derivado | None = None,
) -> InfoDiseno:
    """Valida, guarda y mide un diseño PNG, JPG o PDF.

    Los PNG y JPG se guardan tal como llegan; los PDF, como PNG a 300 dpi.
    derivado evita volver a recorrer una imagen cuya vista y máscara ya se formaron.
    """
    if max_bytes is not None and len(archivo_bytes) > max_bytes:
        raise ValueError(limites.mensaje_peso(nombre, len(archivo_bytes), max_bytes))

    es_jpg = False
    es_pdf = archivo_bytes.startswith(_FIRMA_PDF)
    if es_pdf:
        datos = _pdf_a_png(archivo_bytes, nombre)
    elif archivo_bytes.startswith(_FIRMA_PNG):
        datos = archivo_bytes
    elif archivo_bytes.startswith(_FIRMA_JPG):
        datos = archivo_bytes
        es_jpg = True
    else:
        raise ValueError("Formato no admitido: el archivo debe ser PNG, JPG o PDF.")

    ancho, alto, transparente, dpi = _leer_encabezado(datos, nombre)
    if derivado is None:  # un recorte viene de una imagen ya admitida
        _revisar_pixeles(nombre, ancho, alto)
    if es_pdf:
        dpi = float(DPI_PDF)
    tiene_alfa = transparente and not es_jpg

    carpeta = Path(carpeta)
    carpeta.mkdir(parents=True, exist_ok=True)
    id_diseno = uuid.uuid4().hex
    ruta = carpeta / f"{id_diseno}.{'jpg' if es_jpg else 'png'}"
    miniatura_ruta = carpeta / f"{id_diseno}_mini.png"
    try:
        ruta.write_bytes(datos)
        if derivado is None:
            with imagenes.exclusiva(ancho * alto):
                derivado = imagenes.derivar(ruta, mascara=tiene_alfa, umbral=UMBRAL_ALFA)
        else:
            derivado.guardar(ruta)
        contenido, radio = _medir_contenido(ancho, alto, derivado.extremos)
        with Image.open(imagenes.ruta_vista(ruta)) as vista:
            miniatura = vista.convert("RGB") if es_jpg else vista.copy()
        miniatura.thumbnail((LADO_MINIATURA, LADO_MINIATURA))
        miniatura.save(miniatura_ruta, "PNG")
    except Exception:
        for archivo in (ruta, miniatura_ruta, imagenes.ruta_vista(ruta),
                        imagenes.ruta_mascara(ruta)):
            archivo.unlink(missing_ok=True)
        raise

    return InfoDiseno(
        id=id_diseno,
        nombre=nombre,
        ruta=str(ruta),
        ancho_px=ancho,
        alto_px=alto,
        tiene_alfa=tiene_alfa,
        dpi=dpi,
        contenido_px=contenido,
        radio_px=radio,
    )


def colocar(
    info: InfoDiseno,
    ancho_mm: float,
    alto_mm: float,
    forma: FormaSticker,
    modo: ModoColocacion,
    ajuste_mm: float = 0.0,
    padding_mm: float = 2.0,
    umbral_alfa: int = UMBRAL_SILUETA,
    rellenar_huecos: bool = True,
    candado: bool = False,
    ancla: str | None = None,
) -> Ubicacion:
    """Calcula dónde dibujar la imagen para centrar su contenido en la caja de corte.

    El dibujo ocupa la caja de corte menos ajuste_mm por cada lado: queda dentro si el
    ajuste es positivo y sale del corte si es negativo.
    """
    if forma == "silueta":
        # La imagen debe quedar alineada con los contornos calculados.
        silueta = calcular_silueta(
            info, ancho_mm, alto_mm, ajuste_mm, umbral_alfa, rellenar_huecos, ancla
        )
        x, y, ancho, alto = silueta.imagen
        return Ubicacion(x=x, y=y, ancho=ancho, alto=alto, dibujo=silueta.dibujo)

    x0, y0, x1, y1 = info.contenido_px
    cw = x1 - x0
    ch = y1 - y0
    ccx = (x0 + x1) / 2.0
    ccy = (y0 + y1) / 2.0
    if cw <= 0 or ch <= 0:
        raise ValueError("El diseño no tiene contenido visible.")
    if modo not in ("cubrir", "ajustar", "estirar"):
        raise ValueError('El modo debe ser "cubrir", "ajustar" o "estirar".')

    w = float(ancho_mm)
    h = float(alto_mm)
    a = float(ajuste_mm)
    ancho_dibujo = w - 2 * a
    alto_dibujo = h - 2 * a
    if ancho_dibujo <= 0 or alto_dibujo <= 0:
        raise ValueError("El ajuste de corte no deja espacio para el diseño.")
    if modo == "estirar" and candado:
        modo = "cubrir"  # con el candado cerrado el dibujo no se deforma

    if modo == "ajustar":
        # Hacia adentro no hay borde blanco, así que el padding no aplica.
        margen = a + (float(padding_mm) if a >= 0 else 0.0)
        if w - 2 * margen <= 0 or h - 2 * margen <= 0:
            raise ValueError("El padding no deja espacio para el diseño.")
        if forma == "circulo":
            if info.radio_px <= 0:
                raise ValueError("El diseño no tiene contenido visible.")
            sx = sy = (w / 2.0 - margen) / info.radio_px
        else:
            sx = sy = min((w - 2 * margen) / cw, (h - 2 * margen) / ch)
        dibujo = (cw * sx, ch * sy)
    else:
        sx = ancho_dibujo / cw
        sy = alto_dibujo / ch
        if modo == "cubrir":
            sx = sy = max(sx, sy)
        dibujo = (ancho_dibujo, alto_dibujo)

    return Ubicacion(
        x=w / 2.0 - ccx * sx,
        y=h / 2.0 - ccy * sy,
        ancho=info.ancho_px * sx,
        alto=info.alto_px * sy,
        dibujo=dibujo,
    )


def dpi_efectivo(info: InfoDiseno, ubic: Ubicacion) -> float:
    return info.ancho_px / (ubic.ancho / MM_POR_PULGADA)


def detalle_resolucion(
    info: InfoDiseno, ubic: Ubicacion, minimo: float = DPI_MINIMO
) -> str | None:
    """"se imprimirá a N dpi; …" si la imagen queda por debajo del mínimo."""
    dpi = dpi_efectivo(info, ubic)
    if dpi >= minimo:
        return None
    return f"se imprimirá a {dpi:.0f} dpi; se recomiendan al menos {minimo:.0f} dpi."


def aviso_resolucion(
    info: InfoDiseno, ubic: Ubicacion, minimo: float = DPI_MINIMO
) -> str | None:
    detalle = detalle_resolucion(info, ubic, minimo)
    return f"El diseño {info.nombre!r} {detalle}" if detalle else None
