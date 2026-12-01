"""Biblioteca de diseños de sticker compartida por todos los usuarios, guardada en disco."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
import unicodedata
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from . import imagenes
from .disenos import InfoDiseno, cargar_diseno


ORDENES = ("reciente", "nombre", "uso")
MAX_NOMBRE = 80
HORAS_TEMPORAL = 24  # una temporal se borra tras este tiempo sin usarse

# Marcas de trabajos, limpieza y traslados leen y reescriben fichas: de uno en uno.
CANDADO = threading.RLock()

_ID = re.compile(r"[0-9a-f]{32}")
_CAMPOS_INFO = (
    "id", "nombre", "ruta", "ancho_px", "alto_px", "tiene_alfa", "dpi", "contenido_px", "radio_px",
)


def _ahora() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalizar(texto: str) -> str:
    descompuesto = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in descompuesto if not unicodedata.combining(c)).casefold()


def _escribir_json(ruta: Path, datos: dict) -> None:
    temporal = ruta.with_name(ruta.name + ".tmp")
    temporal.write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporal, ruta)


def es_id(valor) -> bool:
    return isinstance(valor, str) and bool(_ID.fullmatch(valor))


def _ruta_json(raiz: Path, id_diseno: str) -> Path:
    if not es_id(id_diseno):
        raise LookupError("El diseño no existe.")
    ruta = raiz / f"{id_diseno}.json"
    if not ruta.is_file():
        raise LookupError("El diseño no existe.")
    return ruta


def _leer(ruta: Path) -> dict:
    return json.loads(ruta.read_text(encoding="utf-8"))


def _todos(raiz: Path) -> list[dict]:
    if not raiz.is_dir():
        return []
    registros = []
    for ruta in raiz.glob("*.json"):
        if not _ID.fullmatch(ruta.stem):
            continue
        try:
            registros.append(_leer(ruta))
        except (OSError, ValueError):
            continue
    return registros


def _validar_nombre(nombre) -> str:
    if not isinstance(nombre, str):
        raise ValueError("El nombre debe ser texto.")
    nombre = nombre.strip()
    if not 1 <= len(nombre) <= MAX_NOMBRE:
        raise ValueError(f"El nombre debe tener entre 1 y {MAX_NOMBRE} caracteres.")
    return nombre


def agregar(raiz, datos: bytes, nombre: str, id_usuario, nombre_usuario) -> dict:
    """Guarda un diseño; si el mismo archivo ya existe devuelve ese con "duplicado": True."""
    raiz = Path(raiz)
    sha256 = hashlib.sha256(datos).hexdigest()
    for registro in _todos(raiz):
        if registro.get("sha256") == sha256:
            return {**registro, "duplicado": True}

    return {**_registrar(raiz, datos, nombre, id_usuario, nombre_usuario), "duplicado": False}


def agregar_temporal(
    raiz, datos: bytes, nombre: str, id_usuario, nombre_usuario, sugerido_mm=None,
    derivado=None,
) -> dict:
    """Guarda una imagen temporal con el formato de la biblioteca.

    No busca duplicados: dos figuras idénticas de un trabajo son diseños distintos.
    sugerido_mm es la medida propuesta si después se guarda en la biblioteca.
    """
    extra = {"sugerido_mm": [round(float(v), 3) for v in sugerido_mm]} if sugerido_mm else {}
    # Viene de una imagen ya admitida: el límite de subida no aplica.
    return _registrar(Path(raiz), datos, nombre, id_usuario, nombre_usuario,
                      extra, max_bytes=None, derivado=derivado)


def _registrar(
    raiz: Path, datos: bytes, nombre: str, id_usuario, nombre_usuario, extra=None, **opciones
) -> dict:
    nombre = (nombre or "").strip()[:MAX_NOMBRE] or "diseño"
    info = cargar_diseno(datos, nombre, raiz, **opciones)
    registro = {
        **asdict(info),
        "contenido_px": list(info.contenido_px),
        "ruta": Path(info.ruta).name,
        "sha256": hashlib.sha256(datos).hexdigest(),
        "subido_por": id_usuario,
        "subido_por_nombre": nombre_usuario,
        "fecha": _ahora(),
        "usos": 0,
        "ultimo_uso": None,
        **(extra or {}),
    }
    _escribir_json(raiz / f"{info.id}.json", registro)
    return registro


def guardar_temporal(raiz_temporales, raiz, id_diseno: str, id_usuario, nombre_usuario) -> dict:
    """Pasa una imagen temporal a la biblioteca conservando su identificador.

    Si la biblioteca ya tiene la misma imagen devuelve esa, con "duplicado": True,
    y la temporal se queda como está.
    """
    origen = Path(raiz_temporales)
    raiz = Path(raiz)
    with CANDADO:
        registro = _leer(_ruta_json(origen, id_diseno))
        for existente in _todos(raiz):
            if existente.get("sha256") == registro.get("sha256"):
                return {**existente, "duplicado": True}
        registro.pop("trabajos", None)  # en la biblioteca no se borra sola
        registro.update(
            subido_por=id_usuario, subido_por_nombre=nombre_usuario, fecha=_ahora()
        )
        _trasladar(origen, raiz, id_diseno, registro)
    return {**registro, "duplicado": False}


def convertir_en_temporal(raiz, raiz_temporales, id_diseno: str, trabajos) -> dict:
    """Saca un diseño de la biblioteca sin borrar su archivo: queda como temporal
    protegida por los trabajos guardados indicados."""
    raiz = Path(raiz)
    with CANDADO:
        registro = _leer(_ruta_json(raiz, id_diseno))
        registro["trabajos"] = sorted(set(trabajos))
        _trasladar(raiz, Path(raiz_temporales), id_diseno, registro)
    return registro


def _trasladar(origen: Path, destino: Path, id_diseno: str, registro: dict) -> None:
    """Mueve un diseño a otra carpeta con el mismo identificador."""
    destino.mkdir(parents=True, exist_ok=True)
    for archivo in _archivos(origen, registro, id_diseno):
        if archivo.is_file():
            shutil.copy2(archivo, destino / archivo.name)
    _escribir_json(destino / f"{id_diseno}.json", registro)
    borrar(origen, id_diseno)


def usar_temporales(raiz, ids) -> None:
    """Registra el último uso de imágenes temporales: la fecha de modificación de su ficha.

    Cambiar la fecha no reescribe el archivo, así que varios usos a la vez no chocan.
    Los identificadores que no son temporales se ignoran.
    """
    raiz = Path(raiz)
    for id_diseno in set(ids):
        try:
            os.utime(_ruta_json(raiz, id_diseno))
        except (LookupError, OSError):
            continue


def marcar_trabajo(raiz, id_diseno: str, id_trabajo: str) -> None:
    """Un trabajo guardado usa esta temporal: la limpieza ya no la borra."""
    _cambiar_trabajos(raiz, id_diseno, lambda trabajos: trabajos | {id_trabajo})


def liberar_trabajo(raiz, id_diseno: str, id_trabajo: str) -> None:
    _cambiar_trabajos(raiz, id_diseno, lambda trabajos: trabajos - {id_trabajo})


def _cambiar_trabajos(raiz, id_diseno: str, cambio) -> None:
    """Reescribe la ficha, así que las 24 horas vuelven a contar desde ahora."""
    with CANDADO:
        ruta = _ruta_json(Path(raiz), id_diseno)
        registro = _leer(ruta)
        registro["trabajos"] = sorted(cambio(set(registro.get("trabajos", []))))
        _escribir_json(ruta, registro)


def descartar_temporal(raiz, id_diseno: str) -> None:
    """Borra una temporal que ya no se necesita, salvo que la use un trabajo guardado."""
    with CANDADO:
        if not leer(raiz, id_diseno).get("trabajos"):
            borrar(raiz, id_diseno)


def limpiar_temporales(raiz, ahora: float | None = None) -> list[str]:
    """Borra las temporales sin usar en HORAS_TEMPORAL y los archivos sueltos así de viejos.

    Recibe la carpeta de temporales. Devuelve los identificadores borrados.
    """
    with CANDADO:
        return _limpiar(Path(raiz), ahora)


def _limpiar(raiz: Path, ahora: float | None) -> list[str]:
    if not raiz.is_dir():
        return []
    limite = (time.time() if ahora is None else ahora) - HORAS_TEMPORAL * 3600
    vencidas: list[str] = []
    for ficha in raiz.glob("*.json"):
        if not _ID.fullmatch(ficha.stem):
            continue
        try:
            if ficha.stat().st_mtime >= limite:
                continue
            try:
                protegida = bool(_leer(ficha).get("trabajos"))
            except ValueError:
                protegida = False  # ficha dañada: no sirve a ningún trabajo
            # Se revisa de nuevo por si se usó mientras tanto.
            if protegida or ficha.stat().st_mtime >= limite:
                continue
            ficha.unlink()
        except OSError:
            continue
        vencidas.append(ficha.stem)

    for archivo in raiz.iterdir():
        id_diseno = archivo.name[:32]
        if _ID.fullmatch(id_diseno) and (raiz / f"{id_diseno}.json").is_file():
            continue  # pertenece a una temporal vigente
        try:
            if archivo.is_file() and (id_diseno in vencidas or archivo.stat().st_mtime < limite):
                archivo.unlink()
        except OSError:
            continue  # en Windows puede estar abierto; se borrará en otra pasada
    return vencidas


def listar(raiz, buscar: str = "", orden: str = "reciente") -> list[dict]:
    """Diseños de la biblioteca filtrados por nombre (sin acentos ni mayúsculas)."""
    if orden not in ORDENES:
        raise ValueError(f"orden debe ser uno de: {', '.join(ORDENES)}.")
    registros = _todos(Path(raiz))
    termino = _normalizar(buscar or "").strip()
    if termino:
        registros = [r for r in registros if termino in _normalizar(r.get("nombre", ""))]
    if orden == "nombre":
        registros.sort(key=lambda r: _normalizar(r.get("nombre", "")))
    elif orden == "uso":
        registros.sort(key=lambda r: (r.get("usos", 0), r.get("ultimo_uso") or ""), reverse=True)
    else:
        registros.sort(key=lambda r: r.get("fecha", ""), reverse=True)
    return registros


def leer(raiz, id_diseno: str) -> dict:
    return _leer(_ruta_json(Path(raiz), id_diseno))


def obtener(raiz, id_diseno: str) -> InfoDiseno:
    raiz = Path(raiz)
    registro = _leer(_ruta_json(raiz, id_diseno))
    datos = {campo: registro[campo] for campo in _CAMPOS_INFO}
    datos["contenido_px"] = tuple(datos["contenido_px"])
    datos["ruta"] = str(raiz / Path(datos["ruta"]).name)
    return InfoDiseno(**datos)


def _archivos(raiz: Path, registro: dict, id_diseno: str) -> list[Path]:
    """La imagen original de un diseño y sus derivados."""
    original = raiz / Path(registro.get("ruta", "")).name
    return [
        original,
        raiz / f"{id_diseno}_mini.png",
        imagenes.ruta_vista(original),
        imagenes.ruta_mascara(original),
    ]


def ruta_vista(raiz, id_diseno: str) -> Path:
    """Imagen ligera para la vista previa; se crea la primera vez que se pide."""
    original = Path(obtener(raiz, id_diseno).ruta)
    try:
        return imagenes.asegurar_vista(original)
    except (OSError, ValueError) as exc:
        raise LookupError("El diseño no tiene vista previa.") from exc


def ruta_miniatura(raiz, id_diseno: str) -> Path:
    raiz = Path(raiz)
    _ruta_json(raiz, id_diseno)
    ruta = raiz / f"{id_diseno}_mini.png"
    if not ruta.is_file():
        raise LookupError("El diseño no tiene miniatura.")
    return ruta


def renombrar(raiz, id_diseno: str, nombre: str) -> dict:
    ruta = _ruta_json(Path(raiz), id_diseno)
    registro = _leer(ruta)
    registro["nombre"] = _validar_nombre(nombre)
    _escribir_json(ruta, registro)
    return registro


def borrar(raiz, id_diseno: str) -> None:
    raiz = Path(raiz)
    ruta = _ruta_json(raiz, id_diseno)
    registro = _leer(ruta)
    for archivo in (*_archivos(raiz, registro, id_diseno), ruta):
        if archivo.is_file() and archivo.parent == raiz:
            archivo.unlink()


def marcar_uso(raiz, ids) -> None:
    raiz = Path(raiz)
    ahora = _ahora()
    for id_diseno in set(ids):
        try:
            ruta = _ruta_json(raiz, id_diseno)
        except LookupError:
            continue
        registro = _leer(ruta)
        registro["usos"] = int(registro.get("usos", 0)) + 1
        registro["ultimo_uso"] = ahora
        _escribir_json(ruta, registro)
