"""Imágenes grandes por franjas, sin copiarlas enteras en memoria.

Las franjas se leen con libvips (pyvips), que no necesita decodificar la imagen
completa. Si pyvips no se puede importar se usa Pillow, que sí la decodifica una vez
y por eso admite menos megapíxeles. Todo lo demás trabaja sobre las franjas.
"""

from __future__ import annotations

import io
import logging
import os
import struct
import threading
import uuid
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from math import ceil, floor
from pathlib import Path

import numpy as np
from PIL import Image

from . import limites


registro = logging.getLogger(__name__)

ALTO_FRANJA = 256
# Con la imagen ya cargada por Pillow, las franjas chicas evitan que el sistema
# acumule memoria liberada (varios cientos de MB).
ALTO_FRANJA_SIN_VIPS = 16
LADO_VISTA = 1200  # vista previa
LADO_MASCARA = 8000  # transparencia reducida con la que se calcula la silueta
LADO_TRABAJO_SIN_VIPS = 4000  # sin libvips queda menos memoria para calcularla
PIXELES_PESADOS = 25_000_000  # desde aquí las operaciones se hacen de una en una
ERROR_LECTURA = "La imagen está dañada o no se puede leer."


def _importar_vips():
    try:
        import pyvips

        pyvips.Image.black(1, 1).write_to_memory()  # que la biblioteca nativa responda
        pyvips.cache_set_max(0)  # sin caché de operaciones: ahorra memoria
        return pyvips
    except Exception as exc:  # falta el paquete o la biblioteca nativa
        registro.warning(
            "pyvips no está disponible (%s: %s). Las imágenes grandes se procesan con "
            "Pillow y el límite baja a %d megapíxeles.",
            type(exc).__name__, exc, limites.MAX_MEGAPIXELES_SIN_VIPS,
        )
        return None


pyvips = _importar_vips()


def max_megapixeles() -> int:
    return limites.MAX_MEGAPIXELES if pyvips is not None else limites.MAX_MEGAPIXELES_SIN_VIPS


def lado_de_trabajo() -> int:
    """Lado máximo de la máscara con la que se calcula una silueta."""
    return LADO_MASCARA if pyvips is not None else LADO_TRABAJO_SIN_VIPS


_candado = threading.RLock()


@contextmanager
def exclusiva(pixeles: int):
    """Una sola operación con imágenes grandes a la vez, para no sumar su memoria."""
    if pixeles <= PIXELES_PESADOS:
        yield
        return
    with _candado:
        yield


def dimensiones(ruta) -> tuple[int, int]:
    with Image.open(ruta) as imagen:  # solo lee el encabezado
        return imagen.size


# --- Lectura por franjas ----------------------------------------------------

def _franjas_vips(ruta: str, alto: int):
    imagen = pyvips.Image.new_from_file(ruta, access="sequential", fail_on="error")
    if imagen.interpretation != "srgb" or imagen.format != "uchar":
        imagen = imagen.colourspace("srgb")
    if not imagen.hasalpha():
        imagen = imagen.addalpha()
    for y in range(0, imagen.height, alto):
        filas = min(alto, imagen.height - y)
        datos = imagen.crop(0, y, imagen.width, filas).write_to_memory()
        yield y, np.frombuffer(datos, np.uint8).reshape(filas, imagen.width, 4)


def _franjas_pillow(ruta: str, alto: int):
    with Image.open(ruta) as imagen:
        imagen.load()
        ancho, total = imagen.size
        for y in range(0, total, alto):
            trozo = imagen.crop((0, y, ancho, min(total, y + alto)))
            if trozo.mode.startswith("I"):  # gris de 16 bits
                trozo = Image.fromarray((np.asarray(trozo) >> 8).astype(np.uint8))
            if trozo.mode != "RGBA":
                trozo = trozo.convert("RGBA")
            yield y, np.asarray(trozo)


def franjas(ruta, alto: int | None = None) -> Iterator[tuple[int, np.ndarray]]:
    """Franjas (y, filas RGBA de 8 bits) de arriba abajo."""
    if pyvips is not None:
        lector, alto = _franjas_vips, alto or ALTO_FRANJA
    else:
        lector, alto = _franjas_pillow, alto or ALTO_FRANJA_SIN_VIPS
    try:
        yield from lector(str(ruta), alto)
    except Exception as exc:
        raise ValueError(ERROR_LECTURA) from exc


# --- Reducción --------------------------------------------------------------

class _Reductor:
    """Reduce una imagen que llega por franjas, sin costuras entre ellas."""

    def __init__(self, origen: tuple[int, int], destino: tuple[int, int], filtro):
        self.ancho, self.alto = origen
        self.ancho_destino, self.alto_destino = destino
        self.filtro = filtro
        self.escala = self.alto / self.alto_destino
        soporte = 3 if filtro == Image.Resampling.LANCZOS else 1
        self.margen = ceil(soporte * max(1.0, self.escala)) + 1  # filas vecinas necesarias
        self.filas: np.ndarray | None = None
        self.inicio = 0  # fila de origen en la que empieza lo acumulado
        self.hechas = 0  # filas de destino ya entregadas

    def agregar(self, franja: np.ndarray) -> np.ndarray | None:
        self.filas = franja if self.filas is None else np.concatenate([self.filas, franja])
        disponibles = self.inicio + len(self.filas)
        if disponibles >= self.alto:
            hasta = self.alto_destino
        else:
            hasta = min(self.alto_destino, floor((disponibles - self.margen) / self.escala))
        if hasta <= self.hechas:
            return None
        caja = (
            0,
            self.hechas * self.escala - self.inicio,
            self.ancho,
            min(len(self.filas), hasta * self.escala - self.inicio),
        )
        bloque = Image.fromarray(np.ascontiguousarray(self.filas)).resize(
            (self.ancho_destino, hasta - self.hechas), self.filtro, box=caja
        )
        self.hechas = hasta
        nuevo = max(self.inicio, floor(hasta * self.escala) - self.margen)
        self.filas = self.filas[nuevo - self.inicio:]
        self.inicio = nuevo
        return np.asarray(bloque)


def reducida_por_franjas(ruta, destino: tuple[int, int]) -> Iterator[np.ndarray]:
    """Bloques de filas RGBA de la imagen reducida a destino (nunca amplía)."""
    origen = dimensiones(ruta)
    reductor = None
    if destino != origen:
        reductor = _Reductor(origen, destino, Image.Resampling.LANCZOS)
    for _, franja in franjas(ruta):
        bloque = franja if reductor is None else reductor.agregar(franja)
        if bloque is not None:
            yield bloque


def reducida(ruta, destino: tuple[int, int]) -> Image.Image:
    salida = Image.new("RGBA", destino)
    y = 0
    for bloque in reducida_por_franjas(ruta, destino):
        salida.paste(Image.fromarray(np.ascontiguousarray(bloque)), (0, y))
        y += len(bloque)
    return salida


# --- Derivados: vista previa y máscara de transparencia ---------------------

def ajustado(tamano: tuple[int, int], lado: int) -> tuple[int, int]:
    """Tamaño con el lado mayor limitado a `lado`, sin ampliar."""
    ancho, alto = tamano
    factor = min(1.0, lado / max(ancho, alto))
    return max(1, round(ancho * factor)), max(1, round(alto * factor))


def ruta_vista(ruta) -> Path:
    return Path(ruta).with_name(f"{Path(ruta).stem}_vista.png")


def ruta_mascara(ruta) -> Path:
    return Path(ruta).with_name(f"{Path(ruta).stem}_mascara.png")


class _Destino:
    """Copia reducida que se va llenando; reserva memoria solo al recibir la primera franja."""

    def __init__(self, origen: tuple[int, int], lado: int, modo: str):
        self.tamano = ajustado(origen, lado)
        self.modo = modo
        self.reductor = (
            _Reductor(origen, self.tamano, Image.Resampling.BOX) if self.tamano != origen else None
        )
        self.imagen: Image.Image | None = None
        self.y = 0

    def agregar(self, franja: np.ndarray) -> None:
        bloque = franja if self.reductor is None else self.reductor.agregar(franja)
        if bloque is not None:
            if self.imagen is None:
                self.imagen = Image.new(self.modo, self.tamano)
            self.imagen.paste(Image.fromarray(np.ascontiguousarray(bloque)), (0, self.y))
            self.y += len(bloque)

    def png(self, compresion: int) -> bytes:
        salida = io.BytesIO()
        self.imagen.save(salida, "PNG", compress_level=compresion)
        self.imagen = self.reductor = None
        return salida.getvalue()


def _escribir_de_una_vez(ruta: Path, datos: bytes) -> None:
    temporal = ruta.with_name(f"{ruta.name}.{uuid.uuid4().hex}.tmp")
    temporal.write_bytes(datos)
    os.replace(temporal, ruta)


@dataclass
class Derivado:
    """Lo que se obtiene al recorrer una imagen."""

    vista: bytes | None
    mascara: bytes | None
    # Con máscara: primera y última columna visibles de cada fila (-1 si no hay).
    extremos: tuple[np.ndarray, np.ndarray] | None

    def guardar(self, ruta) -> None:
        if self.vista is not None:
            _escribir_de_una_vez(ruta_vista(ruta), self.vista)
        if self.mascara is not None:
            _escribir_de_una_vez(ruta_mascara(ruta), self.mascara)


class Derivados:
    """Forma la vista previa y la máscara con las franjas de una imagen."""

    def __init__(
        self, tamano: tuple[int, int], vista: bool = True, mascara: bool = False,
        umbral: int = 8,
    ):
        self.ancho, alto = tamano
        self.umbral = umbral
        self._vista = _Destino(tamano, LADO_VISTA, "RGBA") if vista else None
        self._mascara = _Destino(tamano, LADO_MASCARA, "L") if mascara else None
        self._primeras = np.full(alto if mascara else 0, -1, np.int64)
        self._ultimas = self._primeras.copy()
        self._y = 0

    def agregar(self, franja: np.ndarray) -> None:
        if self._vista:
            self._vista.agregar(franja)
        if self._mascara:
            alfa = franja[:, :, 3]
            self._mascara.agregar(alfa)
            opaca = alfa > self.umbral
            hay = opaca.any(axis=1)
            filas = slice(self._y, self._y + len(franja))
            self._primeras[filas] = np.where(hay, opaca.argmax(axis=1), -1)
            self._ultimas[filas] = np.where(
                hay, self.ancho - 1 - opaca[:, ::-1].argmax(axis=1), -1
            )
        self._y += len(franja)

    def terminar(self) -> Derivado:
        return Derivado(
            self._vista.png(3) if self._vista else None,
            self._mascara.png(1) if self._mascara else None,
            (self._primeras, self._ultimas) if self._mascara else None,
        )


def derivar(ruta, vista: bool = True, mascara: bool = False, umbral: int = 8) -> Derivado:
    """Recorre la imagen una sola vez y guarda sus derivados junto a ella."""
    derivados = Derivados(dimensiones(ruta), vista, mascara, umbral)
    for _, franja in franjas(ruta):
        derivados.agregar(franja)
    resultado = derivados.terminar()
    resultado.guardar(ruta)
    return resultado


def _asegurar(ruta, destino: Path, **opciones) -> Path:
    """Crea al primer uso los derivados de diseños guardados antes de que existieran."""
    if not destino.is_file():
        ancho, alto = dimensiones(ruta)
        with exclusiva(ancho * alto):
            if not destino.is_file():
                derivar(ruta, **opciones)
    return destino


def asegurar_vista(ruta) -> Path:
    return _asegurar(ruta, ruta_vista(ruta), vista=True)


def asegurar_mascara(ruta) -> Path:
    return _asegurar(ruta, ruta_mascara(ruta), vista=False, mascara=True)


# --- Escritura por franjas --------------------------------------------------

class EscritorPNG:
    """PNG RGBA de 8 bits escrito fila a fila, sin tener la imagen completa."""

    def __init__(self, ancho: int, alto: int, icc: bytes | None = None):
        self.ancho = ancho
        self.alto = alto
        self.escritas = 0
        self._salida = io.BytesIO()
        self._salida.write(b"\x89PNG\r\n\x1a\n")
        self._bloque(b"IHDR", struct.pack(">IIBBBBB", ancho, alto, 8, 6, 0, 0, 0))
        if icc:
            self._bloque(b"iCCP", b"icc\0\0" + zlib.compress(icc))
        self._compresor = zlib.compressobj(6)
        self._anterior = np.zeros(ancho * 4, np.uint8)

    def _bloque(self, tipo: bytes, datos: bytes) -> None:
        self._salida.write(struct.pack(">I", len(datos)) + tipo)
        self._salida.write(datos)
        self._salida.write(struct.pack(">I", zlib.crc32(datos, zlib.crc32(tipo))))

    def escribir(self, filas: np.ndarray) -> None:
        cuantas = len(filas)
        if not cuantas:
            return
        planas = filas.reshape(cuantas, self.ancho * 4)
        filtradas = np.empty((cuantas, 1 + self.ancho * 4), np.uint8)
        filtradas[:, 0] = 2  # filtro "Up": diferencia con la fila de arriba
        filtradas[0, 1:] = planas[0] - self._anterior
        filtradas[1:, 1:] = planas[1:] - planas[:-1]
        self._anterior = planas[-1].copy()
        datos = self._compresor.compress(filtradas.tobytes())
        if datos:
            self._bloque(b"IDAT", datos)
        self.escritas += cuantas

    def rellenar(self, cuantas: int) -> None:
        """Filas transparentes."""
        while cuantas > 0:
            bloque = min(cuantas, ALTO_FRANJA)
            self.escribir(np.zeros((bloque, self.ancho, 4), np.uint8))
            cuantas -= bloque

    def cerrar(self) -> bytes:
        if self.escritas != self.alto:
            raise RuntimeError("El PNG quedó incompleto.")
        self._bloque(b"IDAT", self._compresor.flush())
        self._bloque(b"IEND", b"")
        return self._salida.getvalue()
