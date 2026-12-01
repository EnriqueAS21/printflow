"""Memoria máxima de cada paso con imágenes enormes (opcional: tarda y usa disco).

    STICKERS_PRUEBA_MEMORIA=1 python -m pytest tests/test_stickers_memoria.py -s
    (Windows PowerShell: $env:STICKERS_PRUEBA_MEMORIA=1; python -m pytest tests/test_stickers_memoria.py -s)

Cada paso corre en un proceso nuevo, con la aplicación completa cargada, y se mide
su pico. Con libvips (300 megapíxeles) ningún paso puede pasar del límite. Con Pillow
(100 megapíxeles), que es solo el respaldo, las mediciones se imprimen sin hacer fallar.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


RAIZ = Path(__file__).resolve().parents[1]
LIMITE_MB = 1500

pytestmark = pytest.mark.skipif(
    os.environ.get("STICKERS_PRUEBA_MEMORIA") != "1",
    reason="define STICKERS_PRUEBA_MEMORIA=1 para medir la memoria",
)

PICO = r'''
def pico_mb():
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes
        class Contadores(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
                (n, ctypes.c_size_t) for n in (
                    "PeakWorkingSetSize", "WorkingSetSize", "a", "b", "c", "d", "e", "f")]
        datos = Contadores(); datos.cb = ctypes.sizeof(datos)
        proceso = ctypes.windll.kernel32.GetCurrentProcess
        proceso.restype = wintypes.HANDLE
        info = ctypes.windll.psapi.GetProcessMemoryInfo
        info.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
        info(proceso(), ctypes.byref(datos), datos.cb)
        return datos.PeakWorkingSetSize / 1048576
    import resource
    pico = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return pico / (1048576 if sys.platform == "darwin" else 1024)
'''

CREAR = r'''
import sys
import numpy as np
import pymupdf
from servicios.stickers import imagenes
carpeta, lado = sys.argv[1], int(sys.argv[2])
# Un aro que abarca toda la imagen (el peor recorte posible) y 25 círculos dentro.
escritor = imagenes.EscritorPNG(lado, lado)
x = np.arange(lado, dtype=np.float32) / lado
centros = [0.26 + 0.12 * i for i in range(5)]
for y0 in range(0, lado, 256):
    filas = min(256, lado - y0)
    y = (np.arange(y0, y0 + filas, dtype=np.float32) / lado)[:, None]
    r = np.hypot(x - 0.5, y - 0.5)
    dentro = (r > 0.47) & (r < 0.495)
    for cy in centros:
        if cy + 0.05 < y0 / lado or cy - 0.05 > (y0 + filas) / lado:
            continue
        for cx in centros:
            dentro |= (x - cx) ** 2 + (y - cy) ** 2 < 0.045 ** 2
    franja = np.zeros((filas, lado, 4), np.uint8)
    franja[..., 0] = (x * 255).astype(np.uint8)
    franja[..., 1] = (y * 255).astype(np.uint8)
    franja[..., 2] = 120
    franja[..., 3] = np.where(dentro, 255, 0)
    escritor.escribir(franja)
open(carpeta + "/g.png", "wb").write(escritor.cerrar())
try:
    import pyvips
    pyvips.Image.new_from_file(carpeta + "/g.png", access="sequential").flatten(
        background=[255, 255, 255]).jpegsave(carpeta + "/g.jpg", Q=90)
except Exception:
    from PIL import Image
    Image.open(carpeta + "/g.png").convert("RGB").save(carpeta + "/g.jpg", quality=90)
puntos = lado / 300 * 72
documento = pymupdf.open()
pagina = documento.new_page(width=puntos, height=puntos)
for i in range(5):
    for j in range(5):
        pagina.draw_circle(((i + 1) * puntos / 6, (j + 1) * puntos / 6), puntos / 14, fill=(1, 0, 0))
documento.save(carpeta + "/g.pdf")
'''

PASO = r'''
import io, json, os, sys, time
paso, carpeta, motor = sys.argv[1:4]
''' + PICO + r'''
if motor == "pillow":
    sys.modules["pyvips"] = None
os.environ.update(DATABASE_URL="sqlite:///" + carpeta + "/base.db", SECRET_KEY="x" * 40)
import app as aplicacion  # carga la aplicación completa, como en el servidor
from types import SimpleNamespace
from flask import Flask, g
import rutas.stickers as modulo
from servicios.stickers import imagenes
modulo.registrar = lambda *a, **k: None
modulo.db = SimpleNamespace(session=SimpleNamespace(commit=lambda: None, rollback=lambda: None))
app = Flask("prueba", instance_path=carpeta + "/instance", root_path=aplicacion.app.root_path)
app.register_blueprint(modulo.stickers_bp, url_prefix="/stickers")
app.before_request(lambda: setattr(g, "usuario", SimpleNamespace(
    id_usuario=1, nombre="x", rol="Administrador", activo=True)))
cliente = app.test_client()
ids_ruta = carpeta + "/ids.json"
ids = json.load(open(ids_ruta)) if os.path.exists(ids_ruta) else {}
base = pico_mb()
inicio = time.perf_counter()

def pedir(ruta, cuerpo):
    respuesta = cliente.post("/stickers/api/" + ruta, json=cuerpo)
    assert respuesta.status_code == 200, respuesta.get_json()
    return respuesta

def trabajo(diseno, lado_mm, forma="silueta", **extra):
    return {"tipo": "sin_corte", "hoja": {"ancho_mm": 1300, "alto_mm": 1300},
            "disenos": [{"id": ids[diseno], "ancho_mm": lado_mm, "alto_mm": lado_mm, "cantidad": 1,
                         "forma": forma, "ajuste_mm": -1 if forma != "silueta" else 1,
                         "rellenar_huecos": False, **extra}]}

if paso.startswith("subir-"):
    tipo = paso[6:]
    with open(carpeta + "/g." + tipo, "rb") as archivo:
        datos = cliente.post("/stickers/api/biblioteca", content_type="multipart/form-data",
                             data={"archivos": [(archivo, "g." + tipo)]}).get_json()
    assert datos["agregados"], datos
    ids[tipo] = datos["agregados"][0]["id"]
    json.dump(ids, open(ids_ruta, "w"))
elif paso.startswith("calcular-"):
    datos = pedir("calcular", trabajo("png", int(paso[9:]) * 10)).get_json()
    assert datos["disenos"][ids["png"]]["figuras"] == 26, datos["disenos"]
elif paso == "separar":
    figuras = pedir("disenos/" + ids["png"] + "/separar", {
        "ancho_mm": 300, "alto_mm": 300, "ajuste_mm": 1, "rellenar_huecos": False}).get_json()["figuras"]
    assert len(figuras) == 26
elif paso.startswith("pdf-"):
    _, diseno, forma, cm = paso.split("-")
    assert pedir("exportar/impresion", trabajo(diseno, int(cm) * 10, forma)).data[:5] == b"%PDF-"
elif paso == "plantilla":
    with open(aplicacion.app.root_path + "/tests/fixtures/plantilla_tabloide.pdf", "rb") as archivo:
        cliente.post("/stickers/api/plantillas", content_type="multipart/form-data",
                     data={"archivo": (archivo, "t.pdf"), "nombre": "t", "hoja_fisica": "tabloide"})
    cuerpo = trabajo("png", 200)
    cuerpo.update(tipo="con_corte", plantilla="t")
    assert pedir("exportar/impresion", cuerpo).data[:5] == b"%PDF-"
elif paso == "derivados-antiguos":
    for nombre in os.listdir(carpeta + "/instance/stickers_biblioteca"):
        if nombre.endswith(("_vista.png", "_mascara.png")):
            os.remove(carpeta + "/instance/stickers_biblioteca/" + nombre)
    assert cliente.get("/stickers/api/biblioteca/" + ids["png"] + "/vista").status_code == 200
    pedir("calcular", trabajo("png", 200))
print("MEDIDA " + json.dumps({"base": base, "pico": pico_mb(), "s": time.perf_counter() - inicio,
                              "vips": imagenes.pyvips is not None}))
'''

PASOS = [
    "subir-png", "subir-jpg", "subir-pdf", "calcular-20", "calcular-100", "separar",
    "pdf-png-silueta-30", "pdf-png-silueta-100", "pdf-png-rectangulo-100",
    "pdf-jpg-rectangulo-100", "pdf-pdf-rectangulo-100", "plantilla", "derivados-antiguos",
]


def _correr(guion, *argumentos):
    proceso = subprocess.run(
        [sys.executable, "-c", guion, *map(str, argumentos)], cwd=RAIZ,
        env={**os.environ, "PYTHONPATH": str(RAIZ), "PYTHONIOENCODING": "utf-8"},
        capture_output=True, text=True, encoding="utf-8", timeout=900,
    )
    assert proceso.returncode == 0, proceso.stderr[-3000:]
    return proceso.stdout


@pytest.mark.parametrize("motor, lado", [("libvips", 17320), ("pillow", 9990)],
                         ids=["libvips-300MP", "pillow-100MP"])
def test_memoria_maxima_por_paso(tmp_path, motor, lado):
    if motor == "libvips":
        pytest.importorskip("pyvips", exc_type=ImportError)
    informativo = motor == "pillow"
    excedidos = []
    try:
        _correr(CREAR, tmp_path, lado)
        peso = (tmp_path / "g.png").stat().st_size / 1048576
        print(f"\n{motor}: {lado * lado / 1e6:.0f} megapíxeles, PNG de {peso:.1f} MB")
        for paso in PASOS:
            salida = _correr(PASO, paso, tmp_path.as_posix(), motor)
            medida = json.loads(salida.split("MEDIDA ")[1].splitlines()[0])
            assert medida["vips"] is (motor == "libvips")
            print(f"  {paso:24} base {medida['base']:5.0f} MB   pico {medida['pico']:5.0f} MB"
                  f"   {medida['s']:5.1f} s")
            if medida["pico"] > LIMITE_MB:
                excedidos.append((paso, round(medida["pico"])))
    except Exception as error:
        if not informativo:
            raise
        print(f"  medición del respaldo incompleta: {str(error).strip().splitlines()[-1]}")
    if informativo:
        print(f"  pasos sobre {LIMITE_MB} MB en el respaldo (informativo): {excedidos or 'ninguno'}")
    else:
        assert excedidos == []
