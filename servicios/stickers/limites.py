"""Límites de carga de imágenes del módulo de stickers. Este es el único lugar donde se definen."""

from PIL import Image


MB = 1024 * 1024
MAX_ARCHIVO_MB = 50  # por archivo
MAX_BYTES_ARCHIVO = MAX_ARCHIVO_MB * MB
MAX_BYTES_PETICION = 200 * MB  # un envío completo, con una o varias imágenes
MAX_MEGAPIXELES = 300
MAX_MEGAPIXELES_SIN_VIPS = 100  # sin libvips la imagen se carga entera en memoria

# Pillow solo tiene un ajuste global: avisa por encima de este valor y falla al doble.
# Las fotos de perfil y los logos validan sus propios límites, mucho menores.
Image.MAX_IMAGE_PIXELS = MAX_MEGAPIXELES * 1_000_000


def en_mb(octetos: int) -> str:
    return f"{octetos / MB:.1f} MB"


def mensaje_peso(nombre: str, octetos: int, maximo: int = MAX_BYTES_ARCHIVO) -> str:
    return f"«{nombre}» pesa {en_mb(octetos)}; el límite es {en_mb(maximo)}."
