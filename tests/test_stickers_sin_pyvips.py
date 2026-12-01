"""Si pyvips no se puede importar, la aplicación arranca y trabaja con Pillow.

Cada caso corre en un proceso aparte para simular el fallo desde el arranque.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest


RAIZ = Path(__file__).resolve().parents[1]

GUION = r'''
import io, logging, struct, sys, zlib
from types import SimpleNamespace
%(antes)s
from flask import Flask, g
from PIL import Image
import rutas.stickers as modulo
from servicios.stickers import imagenes

assert imagenes.pyvips is None and imagenes.max_megapixeles() == 100
modulo.registrar = lambda *a, **k: None
modulo.db = SimpleNamespace(session=SimpleNamespace(commit=lambda: None, rollback=lambda: None))
app = Flask(__name__, instance_path=sys.argv[1])
app.register_blueprint(modulo.stickers_bp, url_prefix="/stickers")
app.before_request(lambda: setattr(g, "usuario", SimpleNamespace(
    id_usuario=1, nombre="x", rol="Administrador", activo=True)))
cliente = app.test_client()

def subir(datos, nombre):
    return cliente.post("/stickers/api/biblioteca", content_type="multipart/form-data",
                        data={"archivos": [(io.BytesIO(datos), nombre)]}).get_json()

imagen = Image.new("RGBA", (900, 400), (0, 0, 0, 0))
imagen.paste((200, 0, 0, 255), (50, 50, 350, 350))
imagen.paste((0, 0, 200, 255), (550, 50, 850, 350))
salida = io.BytesIO(); imagen.save(salida, "PNG")
diseno = subir(salida.getvalue(), "dos.png")["agregados"][0]

trabajo = {"tipo": "sin_corte", "hoja": {"ancho_mm": 215.9, "alto_mm": 279.4},
           "disenos": [{"id": diseno["id"], "ancho_mm": 82, "alto_mm": 32, "cantidad": 2,
                        "forma": "silueta", "ajuste_mm": 1}]}
respuesta = cliente.post("/stickers/api/calcular", json=trabajo).get_json()
assert respuesta["success"], respuesta
assert "pyvips" not in str(respuesta).lower()  # el usuario no ve nada técnico
assert cliente.get(f"/stickers/api/biblioteca/{diseno['id']}/vista").status_code == 200
figuras = cliente.post(f"/stickers/api/disenos/{diseno['id']}/separar", json={
    "ancho_mm": 82, "alto_mm": 32, "ajuste_mm": 1}).get_json()["figuras"]
assert len(figuras) == 2
assert cliente.post("/stickers/api/exportar/impresion", json=trabajo).data.startswith(b"%%PDF-")

def bloque(tipo, datos):
    return struct.pack(">I", len(datos)) + tipo + datos + struct.pack(">I", zlib.crc32(tipo + datos))

# Solo el encabezado de una imagen de 110 megapíxeles: se rechaza sin decodificarla.
enorme = (b"\x89PNG\r\n\x1a\n" + bloque(b"IHDR", struct.pack(">IIBBBBB", 11000, 10000, 8, 6, 0, 0, 0))
          + bloque(b"IDAT", zlib.compress(b"\0")) + bloque(b"IEND", b""))
errores = subir(enorme, "enorme.png")["errores"]
assert errores[0]["error"] == "«enorme.png» tiene 110 megapíxeles; el máximo es 100.", errores
print("TODO BIEN")
'''


def _falta(tmp_path):
    return "sys.modules['pyvips'] = None  # import pyvips lanza ImportError"


def _sin_biblioteca_nativa(tmp_path):
    paquete = tmp_path / "falso" / "pyvips"
    paquete.mkdir(parents=True)
    (paquete / "__init__.py").write_text("raise OSError('no se encontró libvips')\n")
    return f"sys.path.insert(0, {str(tmp_path / 'falso')!r})"


def _biblioteca_rota(tmp_path):
    paquete = tmp_path / "falso" / "pyvips"
    paquete.mkdir(parents=True)
    (paquete / "__init__.py").write_text(
        "class Image:\n    @staticmethod\n    def black(*a):\n        raise RuntimeError('rota')\n"
    )
    return f"sys.path.insert(0, {str(tmp_path / 'falso')!r})"


@pytest.mark.parametrize("simular", [_falta, _sin_biblioteca_nativa, _biblioteca_rota],
                         ids=["no-instalado", "falta-libvips", "libvips-rota"])
def test_la_aplicacion_funciona_sin_pyvips(tmp_path, simular):
    guion = GUION % {"antes": simular(tmp_path)}
    proceso = subprocess.run(
        [sys.executable, "-c", guion, str(tmp_path / "instance")],
        cwd=RAIZ, env={**os.environ, "PYTHONPATH": str(RAIZ), "PYTHONIOENCODING": "utf-8"},
        capture_output=True, text=True, encoding="utf-8", timeout=120,
    )
    assert proceso.returncode == 0, proceso.stderr
    assert "TODO BIEN" in proceso.stdout
    # El aviso queda en el registro.
    assert "pyvips no está disponible" in proceso.stderr
    assert "100 megapíxeles" in proceso.stderr
