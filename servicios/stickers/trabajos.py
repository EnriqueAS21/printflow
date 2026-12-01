"""Trabajos de acomodo guardados en el servidor: una ficha JSON y una miniatura por trabajo.

Las imágenes no se copian: las de la biblioteca se guardan por referencia y las
temporales quedan marcadas con el id del trabajo para que la limpieza no las borre.
"""

from __future__ import annotations

import json
import math
import re
import uuid
from pathlib import Path

from . import biblioteca, migracion
from .migracion import VERSION


MAX_NOMBRE = 80
MAX_TEXTO = 200
MAX_DISENOS = 5000

_ID = re.compile(r"[0-9a-f]{32}")
_COLOR = re.compile(r"#[0-9A-Fa-f]{6}")


class TrabajoInexistente(LookupError):
    def __init__(self):
        super().__init__("El trabajo guardado ya no existe.")


class Conflicto(Exception):
    """Otro equipo guardó el trabajo después de que se abrió."""

    def __init__(self, registro: dict):
        super().__init__("El trabajo se guardó desde otro equipo después de que lo abriste.")
        self.registro = registro


# --- Campos que se guardan ----------------------------------------------------
# El estado lo escribe un usuario y lo abren otros: solo pasan campos conocidos
# y del tipo esperado. Los límites de las medidas los valida el cálculo.

def _numero(valor) -> bool:
    return (isinstance(valor, (int, float)) and not isinstance(valor, bool)
            and math.isfinite(valor))


def _entero(valor) -> bool:
    return _numero(valor) and float(valor).is_integer()


def _booleano(valor) -> bool:
    return isinstance(valor, bool)


def _texto(valor) -> bool:
    return isinstance(valor, str) and len(valor) <= MAX_TEXTO


def _identificador(valor) -> bool:
    return isinstance(valor, str) and bool(_ID.fullmatch(valor))


def _opcion(*opciones):
    return lambda valor: isinstance(valor, str) and valor in opciones


def _o_nulo(validar):
    return lambda valor: valor is None or validar(valor)


def _caja(valor) -> bool:
    return isinstance(valor, list) and len(valor) == 4 and all(map(_numero, valor))


_CAMPOS_TRABAJO = {
    "tipo": _opcion("con_corte", "sin_corte"),
    "plantilla": _o_nulo(_texto),
    "ocultar_gris": _booleano,
    "separacion_mm": _numero,
    "rellenar": _booleano,
}
_CAMPOS_HOJA = {
    "preset": _opcion("carta", "tabloide", "personalizada"),
    "ancho_mm": _numero, "alto_mm": _numero, "margen_mm": _numero,
    "orientacion": _opcion("vertical", "horizontal"),
}
_CAMPOS_MARCAS = {
    "activas": _booleano, "tipo": _opcion("L", "cuadro"), "largo_mm": _numero,
    "grosor_mm": _numero, "distancia_borde_mm": _numero, "holgura_mm": _numero,
    "distancia_inferior_mm": _numero, "incluir_corte": _booleano,
}
_CAMPOS_DISENO = {
    "id": _identificador, "nombre": _texto, "cantidad": _entero,
    "ancho_mm": _numero, "alto_mm": _numero,
    "forma": _opcion("rectangulo", "circulo", "silueta"),
    "modo": _opcion("cubrir", "ajustar", "estirar"),
    "sangrado_mm": _numero, "padding_mm": _numero, "radio_esquina_mm": _numero,
    "ajuste_mm": _numero, "color_fondo": _o_nulo(
        lambda v: isinstance(v, str) and bool(_COLOR.fullmatch(v))),
    "candado": _booleano, "ancla": _o_nulo(_opcion("ancho", "alto")),
    "umbral_alfa": _entero, "rellenar_huecos": _booleano,
    "temporal": _booleano, "tiene_alfa": _booleano, "contenido_px": _caja,
    "proporcion": _numero,
    "grupo": _identificador, "grupo_nombre": _texto,
}
_ADMITEN_NULO = ("plantilla", "color_fondo", "ancla")


def _filtrar(datos, campos: dict, donde: str) -> dict:
    if not isinstance(datos, dict):
        raise ValueError(f"{donde} debe ser un objeto.")
    limpio = {}
    for clave, validar in campos.items():
        if clave not in datos or (datos[clave] is None and clave not in _ADMITEN_NULO):
            continue
        if not validar(datos[clave]):
            raise ValueError(f"{donde}.{clave} no es válido.")
        limpio[clave] = datos[clave]
    return limpio


def limpiar_estado(estado) -> dict:
    """Lo que se guarda de la pantalla: hoja, tipo de trabajo y tarjetas."""
    limpio = _filtrar(estado, _CAMPOS_TRABAJO, "estado")
    limpio["hoja"] = _filtrar(estado.get("hoja"), _CAMPOS_HOJA, "estado.hoja")
    limpio["marcas"] = _filtrar(estado.get("marcas"), _CAMPOS_MARCAS, "estado.marcas")
    disenos = estado.get("disenos")
    if not isinstance(disenos, list) or not disenos:
        raise ValueError("Agrega al menos un diseño antes de guardar.")
    if len(disenos) > MAX_DISENOS:
        raise ValueError(f"Un trabajo admite hasta {MAX_DISENOS} diseños.")
    if migracion.es_antigua(estado):
        disenos = [migracion.migrar_diseno(d) for d in disenos]
    limpio["version"] = VERSION
    limpio["disenos"] = [
        _filtrar(d, _CAMPOS_DISENO, f"estado.disenos[{i}]") for i, d in enumerate(disenos)
    ]
    ids = [d.get("id") for d in limpio["disenos"]]
    if None in ids or len(set(ids)) != len(ids):
        raise ValueError("Cada diseño del trabajo necesita un identificador distinto.")
    return limpio


def validar_nombres(nombre, cliente) -> tuple[str, str]:
    if not isinstance(nombre, str) or not 1 <= len(nombre.strip()) <= MAX_NOMBRE:
        raise ValueError(
            f"Escribe el nombre del trabajo (hasta {MAX_NOMBRE} caracteres).")
    cliente = "" if cliente is None else cliente
    if not isinstance(cliente, str) or len(cliente.strip()) > MAX_NOMBRE:
        raise ValueError(f"El cliente admite hasta {MAX_NOMBRE} caracteres.")
    return nombre.strip(), cliente.strip()


# --- Archivos ------------------------------------------------------------------

def _ruta(raiz: Path, id_trabajo) -> Path:
    if not _identificador(id_trabajo):
        raise TrabajoInexistente()
    ruta = raiz / f"{id_trabajo}.json"
    if not ruta.is_file():
        raise TrabajoInexistente()
    return ruta


def leer(raiz, id_trabajo: str) -> dict:
    return _al_dia(json.loads(_ruta(Path(raiz), id_trabajo).read_text(encoding="utf-8")))


def _al_dia(registro: dict) -> dict:
    """Pasa a la versión actual un trabajo antiguo; se reescribe al volver a guardarlo."""
    if registro.get("version", 1) < VERSION:
        estado = registro["estado"]
        estado["disenos"] = [migracion.migrar_diseno(d) for d in estado["disenos"]]
        estado["version"] = registro["version"] = VERSION
    return registro


def _todos(raiz: Path) -> list[dict]:
    if not raiz.is_dir():
        return []
    registros = []
    for ruta in raiz.glob("*.json"):
        if not _ID.fullmatch(ruta.stem):
            continue
        try:
            registros.append(json.loads(ruta.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return registros


def ids_de(registro: dict | None) -> set[str]:
    return {d["id"] for d in registro["estado"]["disenos"]} if registro else set()


def listar(raiz, buscar: str = "") -> list[dict]:
    """Del más reciente al más antiguo, filtrados por nombre o cliente (sin acentos)."""
    registros = _todos(Path(raiz))
    termino = biblioteca._normalizar(buscar or "").strip()
    if termino:
        registros = [
            r for r in registros
            if any(termino in biblioteca._normalizar(r.get(campo, ""))
                   for campo in ("nombre", "cliente"))
        ]
    return sorted(registros, key=lambda r: r.get("modificado", ""), reverse=True)


def que_usan(raiz, id_diseno: str) -> list[dict]:
    return [r for r in listar(raiz) if id_diseno in ids_de(r)]


def ruta_miniatura(raiz, id_trabajo: str) -> Path:
    ruta = _ruta(Path(raiz), id_trabajo).with_suffix(".png")
    if not ruta.is_file():
        raise LookupError("El trabajo no tiene miniatura.")
    return ruta


# --- Guardar y eliminar ---------------------------------------------------------

def _en_temporales(cambio, raiz_temporales, ids, id_trabajo: str) -> None:
    for id_diseno in ids:
        try:
            cambio(raiz_temporales, id_diseno, id_trabajo)
        except LookupError:
            continue  # es de la biblioteca o ya no existe


def guardar(
    raiz, raiz_temporales, estado: dict, nombre: str, cliente: str, total: int,
    miniatura: bytes | None, id_usuario, nombre_usuario,
    id_trabajo: str | None = None, revision: str | None = None,
) -> dict:
    """Crea un trabajo o actualiza uno; estado debe venir de limpiar_estado().

    Para actualizar hay que indicar la revisión que se abrió: si ya no es la
    guardada se lanza Conflicto. Al actualizar se conservan nombre y cliente,
    que solo cambian con renombrar().
    """
    raiz = Path(raiz)
    if id_trabajo is None:
        nombre, cliente = validar_nombres(nombre, cliente)
    with biblioteca.CANDADO:
        anterior = None
        if id_trabajo is None:
            id_trabajo = uuid.uuid4().hex
        else:
            anterior = leer(raiz, id_trabajo)
            if anterior["revision"] != revision:
                raise Conflicto(anterior)
            nombre, cliente = anterior["nombre"], anterior["cliente"]
        ahora = biblioteca._ahora()
        origen = anterior or {
            "creado": ahora, "creado_por": id_usuario, "creado_por_nombre": nombre_usuario,
        }
        registro = {
            "id": id_trabajo,
            "version": VERSION,
            "revision": uuid.uuid4().hex,
            "nombre": nombre,
            "cliente": cliente,
            "total": total,
            **{c: origen.get(c) for c in ("creado", "creado_por", "creado_por_nombre")},
            "modificado": ahora,
            "modificado_por": id_usuario,
            "modificado_por_nombre": nombre_usuario,
            "estado": estado,
        }
        raiz.mkdir(parents=True, exist_ok=True)
        nuevos = ids_de(registro)
        # Primero se protegen las imágenes y al final se liberan las que ya no usa.
        _en_temporales(biblioteca.marcar_trabajo, raiz_temporales, nuevos, id_trabajo)
        imagen = raiz / f"{id_trabajo}.png"
        if miniatura is not None:
            imagen.write_bytes(miniatura)
        else:
            imagen.unlink(missing_ok=True)
        biblioteca._escribir_json(raiz / f"{id_trabajo}.json", registro)
        _en_temporales(
            biblioteca.liberar_trabajo, raiz_temporales, ids_de(anterior) - nuevos, id_trabajo)
    return registro


def renombrar(raiz, id_trabajo: str, nombre, cliente) -> dict:
    """Cambia nombre y cliente sin contar como un guardado: no toca fecha ni revisión."""
    raiz = Path(raiz)
    nombre, cliente = validar_nombres(nombre, cliente)
    with biblioteca.CANDADO:
        registro = leer(raiz, id_trabajo)
        registro.update(nombre=nombre, cliente=cliente)
        biblioteca._escribir_json(raiz / f"{id_trabajo}.json", registro)
    return registro


def eliminar(raiz, raiz_temporales, id_trabajo: str) -> dict:
    raiz = Path(raiz)
    with biblioteca.CANDADO:
        registro = leer(raiz, id_trabajo)
        ruta = raiz / f"{id_trabajo}.json"
        ruta.unlink()
        ruta.with_suffix(".png").unlink(missing_ok=True)
        # Sus temporales vuelven a la regla de 24 horas desde ahora.
        _en_temporales(
            biblioteca.liberar_trabajo, raiz_temporales, ids_de(registro), id_trabajo)
    return registro


def borrar_de_biblioteca(raiz, raiz_biblioteca, raiz_temporales, id_diseno: str) -> list[dict]:
    """Borra un diseño de la biblioteca sin dejar incompletos los trabajos guardados.

    Si alguno lo usa, el archivo pasa a ser una temporal protegida por ellos.
    Devuelve esos trabajos (lista vacía: se borró del todo).
    """
    with biblioteca.CANDADO:
        usan = que_usan(raiz, id_diseno)
        if usan:
            biblioteca.convertir_en_temporal(
                raiz_biblioteca, raiz_temporales, id_diseno, [t["id"] for t in usan])
        else:
            biblioteca.borrar(raiz_biblioteca, id_diseno)
    return usan
