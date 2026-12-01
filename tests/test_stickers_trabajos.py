"""Trabajos guardados en el servidor: guardar, abrir, buscar, permisos e imágenes."""

import io
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from flask import g
from PIL import Image

from test_stickers_api import _subir, app, bitacora, cliente  # noqa: F401
from test_stickers_temporales import (
    _carpeta, _envejecer, _horas_sin_uso, _png, _temporal,
)


@pytest.fixture
def usuario(app):  # noqa: F811
    """Permite cambiar de usuario entre peticiones."""
    actual = SimpleNamespace(id_usuario=1, nombre="Ana", rol="Produccion", activo=True)

    @app.before_request
    def _cambiar():
        g.usuario = SimpleNamespace(**vars(actual))

    return actual


def _como(usuario, id_usuario, nombre, rol="Produccion"):
    usuario.id_usuario, usuario.nombre, usuario.rol = id_usuario, nombre, rol


def _carpeta_trabajos(app) -> Path:  # noqa: F811
    return Path(app.instance_path) / "acomodo" / "trabajos"


def _tarjeta(diseno, **cambios):
    return {
        "id": diseno["id"], "nombre": diseno["nombre"], "cantidad": 3,
        "ancho_mm": 50, "alto_mm": 25, "forma": "rectangulo", "modo": "cubrir",
        "sangrado_mm": 1.5, "padding_mm": 2, "radio_esquina_mm": 3, "ajuste_mm": -1.5,
        "color_fondo": None, "candado": True, "ancla": None, "umbral_alfa": 20,
        "rellenar_huecos": True, "temporal": diseno["temporal"], "tiene_alfa": True,
        "contenido_px": diseno["contenido_px"], "proporcion": 0.5, **cambios,
    }


def _cuerpo(*tarjetas, nombre="Pedido", cliente_="", **cambios):
    estado = {
        "version": 2, "tipo": "sin_corte", "plantilla": None, "ocultar_gris": True,
        "hoja": {"preset": "carta", "ancho_mm": 215.9, "alto_mm": 279.4, "margen_mm": 5,
                 "orientacion": "vertical"},
        "marcas": {"activas": True, "tipo": "L", "largo_mm": 10, "grosor_mm": 0.5,
                   "distancia_borde_mm": 10, "holgura_mm": 3, "distancia_inferior_mm": 40,
                   "incluir_corte": True},
        "separacion_mm": 4, "rellenar": False, "disenos": list(tarjetas),
        "vista": 0, "trabajo": None, "cambios": True,
    }
    calculo = {
        "version": 2, "tipo": estado["tipo"], "plantilla": None,
        "hoja": {k: estado["hoja"][k] for k in ("ancho_mm", "alto_mm", "margen_mm")},
        "separacion_mm": estado["separacion_mm"], "rellenar": estado["rellenar"],
        "disenos": [dict(t) for t in tarjetas],
    }
    return {"nombre": nombre, "cliente": cliente_, "estado": estado, "calculo": calculo, **cambios}


def _instante():
    """Separa dos guardados: en algunos equipos el reloj avanza de 16 en 16 ms."""
    time.sleep(0.02)


def _crear(cliente, *tarjetas, **opciones):  # noqa: F811
    _instante()
    respuesta = cliente.post("/stickers/api/trabajos", json=_cuerpo(*tarjetas, **opciones))
    assert respuesta.status_code == 200, respuesta.get_json()
    return respuesta.get_json()["trabajo"]


def _actualizar(cliente, trabajo, *tarjetas, **opciones):  # noqa: F811
    opciones.setdefault("revision", trabajo["revision"])
    opciones.setdefault("nombre", trabajo["nombre"])
    _instante()
    return cliente.put(f"/stickers/api/trabajos/{trabajo['id']}",
                       json=_cuerpo(*tarjetas, **opciones))


def _abrir(cliente, id_trabajo):  # noqa: F811
    return cliente.get(f"/stickers/api/trabajos/{id_trabajo}")


def _lista(cliente, buscar=""):  # noqa: F811
    return cliente.get("/stickers/api/trabajos", query_string={"buscar": buscar}).get_json()["trabajos"]


def _biblioteca(cliente, **opciones):  # noqa: F811
    nombre = opciones.pop("nombre", "logo.png")
    registro = _subir(cliente, (_png(**opciones), nombre)).get_json()["agregados"][0]
    return {**registro, "temporal": False}


def _marcas(app, id_diseno):  # noqa: F811
    return json.loads((_carpeta(app) / f"{id_diseno}.json").read_text())["trabajos"]


def _limpiar(cliente):  # noqa: F811
    cliente.post("/stickers/api/temporales/limpiar")


# --- Guardar y abrir ----------------------------------------------------------

def test_guardar_y_abrir_conserva_todo(cliente, app, usuario):  # noqa: F811
    biblio, temporal = _biblioteca(cliente), _temporal(cliente, figuras=2)
    tarjetas = [
        _tarjeta(biblio, color_fondo="#00FF00", cantidad=7, candado=False, radio_esquina_mm=4),
        _tarjeta(temporal, forma="silueta", ajuste_mm=1, umbral_alfa=30, rellenar_huecos=False,
                 grupo="a" * 32, grupo_nombre="hoja.png", candado=False),
    ]
    enviado = _cuerpo(*tarjetas, nombre="  Navidad ", cliente_="Café Sol")
    trabajo = cliente.post("/stickers/api/trabajos", json=enviado).get_json()["trabajo"]
    assert trabajo["nombre"] == "Navidad" and trabajo["cliente"] == "Café Sol"
    assert trabajo["total"] == 10
    assert trabajo["creado_por_nombre"] == trabajo["modificado_por_nombre"] == "Ana"
    assert trabajo["creado"] == trabajo["modificado"] and trabajo["puede_eliminar"]

    abierto = _abrir(cliente, trabajo["id"]).get_json()
    assert abierto["version"] == abierto["estado"]["version"] == 2
    estado = abierto["estado"]
    for clave in ("tipo", "plantilla", "ocultar_gris", "hoja", "marcas", "separacion_mm", "rellenar"):
        assert estado[clave] == enviado["estado"][clave], clave
    assert "vista" not in estado and "cambios" not in estado
    for guardada, original in zip(estado["disenos"], tarjetas):
        assert guardada.pop("url_mini") == f"/stickers/api/biblioteca/{original['id']}/miniatura"
        assert guardada == original
    imagen = Image.open(io.BytesIO(cliente.get(trabajo["url_mini"]).data))
    assert imagen.format == "PNG" and max(imagen.size) == 240
    assert len(imagen.convert("RGB").getcolors(100000)) > 3  # no está en blanco


@pytest.mark.parametrize("forma, extra", [
    ("rectangulo", {"modo": "ajustar", "ajuste_mm": 2}),
    ("rectangulo", {"color_fondo": "#123456", "modo": "estirar", "radio_esquina_mm": 8}),
    ("circulo", {"alto_mm": 50}),
    ("silueta", {"ajuste_mm": 2, "color_fondo": "#FFEE00"}),
])
def test_miniatura_con_cada_forma(cliente, usuario, forma, extra):  # noqa: F811
    trabajo = _crear(cliente, _tarjeta(_temporal(cliente, figuras=3), forma=forma, **extra))
    assert cliente.get(trabajo["url_mini"]).status_code == 200


def test_si_la_miniatura_falla_el_trabajo_se_guarda(cliente, usuario, monkeypatch):  # noqa: F811
    import rutas.stickers as modulo
    monkeypatch.setattr(modulo, "miniatura_hoja", lambda *a: 1 / 0)
    assert _crear(cliente, _tarjeta(_temporal(cliente)))["url_mini"] is None


def test_con_candado_se_guarda_la_medida_calculada(cliente, usuario):  # noqa: F811
    tarjeta = _tarjeta(_temporal(cliente), forma="silueta", ajuste_mm=1, candado=True,
                       ancla="ancho", ancho_mm=80, alto_mm=80)
    trabajo = _crear(cliente, tarjeta)
    guardada = _abrir(cliente, trabajo["id"]).get_json()["estado"]["disenos"][0]
    assert guardada["ancho_mm"] == 80 and guardada["alto_mm"] < 60
    assert guardada["proporcion"] == pytest.approx(guardada["alto_mm"] / 80)


@pytest.mark.parametrize("cambios, mensaje", [
    ({"nombre": "   "}, "nombre del trabajo"),
    ({"nombre": "x" * 81}, "nombre del trabajo"),
    ({"cliente": 5}, "cliente"),
    ({"estado": None}, "estado"),
    ({"calculo": None}, "cálculo"),
])
def test_datos_invalidos_no_guardan(cliente, app, usuario, cambios, mensaje):  # noqa: F811
    cuerpo = {**_cuerpo(_tarjeta(_temporal(cliente))), **cambios}
    respuesta = cliente.post("/stickers/api/trabajos", json=cuerpo)
    assert respuesta.status_code == 400 and mensaje in respuesta.get_json()["error"]
    assert not _carpeta_trabajos(app).exists()


def test_sin_disenos_no_se_guarda(cliente, usuario):  # noqa: F811
    respuesta = cliente.post("/stickers/api/trabajos", json=_cuerpo())
    assert "Agrega al menos un diseño" in respuesta.get_json()["error"]


def test_un_acomodo_que_no_se_puede_calcular_no_se_guarda(cliente, app, usuario):  # noqa: F811
    cuerpo = _cuerpo(_tarjeta(_temporal(cliente), ancho_mm=1))
    respuesta = cliente.post("/stickers/api/trabajos", json=cuerpo)
    assert respuesta.status_code == 400 and "ancho" in respuesta.get_json()["error"]
    assert not _carpeta_trabajos(app).exists()


@pytest.mark.parametrize("campo, valor", [
    ("cantidad", '"><img src=x onerror=alert(1)>'),
    ("forma", "<b>"),
    ("color_fondo", "red"),
    ("grupo", "x"),
])
def test_no_se_guardan_valores_de_otro_tipo(cliente, usuario, campo, valor):  # noqa: F811
    # También en tarjetas sin imagen, que el cálculo no revisa.
    tarjeta = _tarjeta({"id": "0" * 32, "nombre": "x", "temporal": True, "contenido_px": [0, 0, 1, 1]})
    tarjeta[campo] = valor
    respuesta = cliente.post("/stickers/api/trabajos", json=_cuerpo(tarjeta))
    assert respuesta.status_code == 400 and campo in respuesta.get_json()["error"]


def test_los_campos_desconocidos_no_se_guardan(cliente, usuario):  # noqa: F811
    cuerpo = _cuerpo(_tarjeta(_temporal(cliente), faltante=False, url_mini="//otro", raro=1))
    cuerpo["estado"]["extra"] = "x"
    trabajo = cliente.post("/stickers/api/trabajos", json=cuerpo).get_json()["trabajo"]
    estado = _abrir(cliente, trabajo["id"]).get_json()["estado"]
    assert "extra" not in estado and "raro" not in estado["disenos"][0]
    assert estado["disenos"][0]["url_mini"].startswith("/stickers/")


def test_un_campo_de_una_version_anterior_se_entrega_para_migrar(cliente, app, usuario):  # noqa: F811
    trabajo = _crear(cliente, _tarjeta(_temporal(cliente)))
    ficha = _carpeta_trabajos(app) / f"{trabajo['id']}.json"
    datos = json.loads(ficha.read_text())
    del datos["estado"]["disenos"][0]["ajuste_mm"]
    datos["estado"]["disenos"][0]["borde_mm"] = 3
    ficha.write_text(json.dumps(datos))
    assert _abrir(cliente, trabajo["id"]).get_json()["estado"]["disenos"][0]["borde_mm"] == 3


# --- Actualizar ---------------------------------------------------------------

def test_actualizar_conserva_la_creacion(cliente, usuario):  # noqa: F811
    diseno = _temporal(cliente)
    primero = _crear(cliente, _tarjeta(diseno))
    _como(usuario, 2, "Beto")
    segundo = _actualizar(cliente, primero, _tarjeta(diseno, cantidad=9)).get_json()["trabajo"]
    assert segundo["id"] == primero["id"] and segundo["revision"] != primero["revision"]
    assert segundo["creado"] == primero["creado"] and segundo["modificado"] > primero["modificado"]
    assert segundo["creado_por_nombre"] == "Ana" and segundo["modificado_por_nombre"] == "Beto"
    assert segundo["total"] == 9 and len(_lista(cliente)) == 1


def test_avisa_si_otro_lo_guardo_despues_de_abrirlo(cliente, usuario):  # noqa: F811
    diseno = _temporal(cliente)
    abierto = _crear(cliente, _tarjeta(diseno))
    _como(usuario, 2, "Beto")
    de_beto = _actualizar(cliente, abierto, _tarjeta(diseno, cantidad=5)).get_json()["trabajo"]
    _como(usuario, 1, "Ana")
    respuesta = _actualizar(cliente, abierto, _tarjeta(diseno, cantidad=8))
    datos = respuesta.get_json()
    assert respuesta.status_code == 409 and datos["codigo"] == "conflicto"
    assert datos["modificado_por_nombre"] == "Beto" and datos["revision"] == de_beto["revision"]
    assert _lista(cliente)[0]["total"] == 5  # no se sobrescribió
    # Sobrescribir es guardar con la revisión que se acaba de informar.
    forzado = _actualizar(cliente, abierto, _tarjeta(diseno, cantidad=8), revision=datos["revision"])
    assert forzado.status_code == 200 and _lista(cliente)[0]["total"] == 8


def test_actualizar_uno_eliminado(cliente, usuario):  # noqa: F811
    diseno = _temporal(cliente)
    trabajo = _crear(cliente, _tarjeta(diseno))
    cliente.delete(f"/stickers/api/trabajos/{trabajo['id']}")
    respuesta = _actualizar(cliente, trabajo, _tarjeta(diseno))
    assert respuesta.status_code == 404
    assert respuesta.get_json()["codigo"] == "trabajo_inexistente"
    assert _abrir(cliente, trabajo["id"]).status_code == 404
    assert _abrir(cliente, "../x").status_code == 404


# --- Lista --------------------------------------------------------------------

def test_lista_por_fecha_y_busqueda_sin_acentos(cliente, usuario):  # noqa: F811
    diseno = _temporal(cliente)
    uno = _crear(cliente, _tarjeta(diseno), nombre="Etiquetas Café", cliente_="Doña Mónica")
    _crear(cliente, _tarjeta(diseno), nombre="Imanes", cliente_="Jose")
    assert [t["nombre"] for t in _lista(cliente)] == ["Imanes", "Etiquetas Café"]
    _actualizar(cliente, uno, _tarjeta(diseno), cliente_="Doña Mónica")
    assert [t["nombre"] for t in _lista(cliente)] == ["Etiquetas Café", "Imanes"]
    assert [t["nombre"] for t in _lista(cliente, "cafe")] == ["Etiquetas Café"]
    assert [t["nombre"] for t in _lista(cliente, "MONICA")] == ["Etiquetas Café"]
    assert [t["nombre"] for t in _lista(cliente, "josé")] == ["Imanes"]
    assert _lista(cliente, "nada") == []


def test_solo_elimina_quien_lo_creo_o_un_administrador(cliente, app, usuario):  # noqa: F811
    diseno = _temporal(cliente)
    primero, segundo = _crear(cliente, _tarjeta(diseno)), _crear(cliente, _tarjeta(diseno))
    _como(usuario, 2, "Beto")
    assert not any(t["puede_eliminar"] for t in _lista(cliente))
    assert _abrir(cliente, primero["id"]).status_code == 200
    # Guardar sí puede, y no pasa a ser su creador.
    assert _actualizar(cliente, primero, _tarjeta(diseno)).status_code == 200
    respuesta = cliente.delete(f"/stickers/api/trabajos/{primero['id']}")
    assert respuesta.status_code == 403 and len(_lista(cliente)) == 2
    _como(usuario, 1, "Ana")
    assert cliente.delete(f"/stickers/api/trabajos/{primero['id']}").status_code == 200
    _como(usuario, 3, "Jefa", "Administrador")
    assert cliente.delete(f"/stickers/api/trabajos/{segundo['id']}").status_code == 200
    assert _lista(cliente) == [] and list(_carpeta_trabajos(app).iterdir()) == []


# --- Imágenes temporales ------------------------------------------------------

def test_las_temporales_guardadas_quedan_protegidas(cliente, app, usuario):  # noqa: F811
    diseno = _temporal(cliente)
    trabajo = _crear(cliente, _tarjeta(diseno))
    assert _marcas(app, diseno["id"]) == [trabajo["id"]]
    assert cliente.get("/stickers/api/biblioteca").get_json()["disenos"] == []
    assert not list(_carpeta_trabajos(app).glob(f"{diseno['id']}*"))  # no se copian
    _envejecer(_carpeta(app))
    _limpiar(cliente)
    assert (_carpeta(app) / f"{diseno['id']}.png").is_file()


def test_quitar_una_temporal_la_libera_desde_ese_momento(cliente, app, usuario):  # noqa: F811
    queda, sale = _temporal(cliente), _temporal(cliente)
    trabajo = _crear(cliente, _tarjeta(queda), _tarjeta(sale))
    _envejecer(_carpeta(app))
    _actualizar(cliente, trabajo, _tarjeta(queda))
    assert _marcas(app, sale["id"]) == [] and _marcas(app, queda["id"]) == [trabajo["id"]]
    assert _horas_sin_uso(_carpeta(app), sale["id"]) < 0.1
    _limpiar(cliente)
    assert (_carpeta(app) / f"{sale['id']}.json").is_file()  # aún no pasan 24 horas
    _envejecer(_carpeta(app))
    _limpiar(cliente)
    assert not (_carpeta(app) / f"{sale['id']}.json").exists()
    assert (_carpeta(app) / f"{queda['id']}.json").is_file()


def test_mientras_otro_trabajo_la_use_sigue_protegida(cliente, app, usuario):  # noqa: F811
    diseno = _temporal(cliente)
    uno = _crear(cliente, _tarjeta(diseno), nombre="Uno")
    dos = _crear(cliente, _tarjeta(diseno), nombre="Dos como nuevo")
    assert _marcas(app, diseno["id"]) == sorted([uno["id"], dos["id"]])
    cliente.delete(f"/stickers/api/trabajos/{uno['id']}")
    _envejecer(_carpeta(app))
    _limpiar(cliente)
    assert _marcas(app, diseno["id"]) == [dos["id"]]
    _envejecer(_carpeta(app))
    cliente.delete(f"/stickers/api/trabajos/{dos['id']}")
    assert _marcas(app, diseno["id"]) == [] and _horas_sin_uso(_carpeta(app), diseno["id"]) < 0.1
    _envejecer(_carpeta(app))
    _limpiar(cliente)
    assert list(_carpeta(app).iterdir()) == []


def test_descartar_no_borra_la_de_un_trabajo(cliente, app, usuario):  # noqa: F811
    diseno = _temporal(cliente)
    _crear(cliente, _tarjeta(diseno))
    cliente.post("/stickers/api/temporales/descartar", json={"ids": [diseno["id"]]})
    assert (_carpeta(app) / f"{diseno['id']}.json").is_file()


def test_guardar_en_biblioteca_una_temporal_de_un_trabajo(cliente, app, usuario):  # noqa: F811
    diseno = _temporal(cliente)
    trabajo = _crear(cliente, _tarjeta(diseno))
    guardado = cliente.post(f"/stickers/api/temporales/{diseno['id']}/guardar").get_json()["diseno"]
    assert "trabajos" not in guardado
    estado = _abrir(cliente, trabajo["id"]).get_json()["estado"]
    calculo = cliente.post("/stickers/api/calcular", json=_cuerpo(*estado["disenos"])["calculo"])
    assert calculo.get_json()["faltantes"] == []


# --- Imágenes de la biblioteca ------------------------------------------------

def _borrar_biblioteca(cliente, id_diseno):  # noqa: F811
    return cliente.delete(f"/stickers/api/biblioteca/{id_diseno}")


def test_la_biblioteca_se_guarda_por_referencia(cliente, app, usuario):  # noqa: F811
    diseno = _biblioteca(cliente)
    _crear(cliente, _tarjeta(diseno))
    assert not _carpeta(app).exists()


def test_borrar_un_diseno_en_uso_lo_deja_como_temporal_protegida(cliente, app, usuario):  # noqa: F811
    diseno = _biblioteca(cliente)
    uno = _crear(cliente, _tarjeta(diseno), nombre="Uno", cliente_="Sol")
    dos = _crear(cliente, _tarjeta(diseno), nombre="Dos")
    usan = cliente.get(f"/stickers/api/biblioteca/{diseno['id']}/trabajos").get_json()["trabajos"]
    assert [(t["nombre"], t["cliente"]) for t in usan] == [("Dos", ""), ("Uno", "Sol")]

    respuesta = _borrar_biblioteca(cliente, diseno["id"]).get_json()
    assert respuesta["temporal"] and {t["id"] for t in respuesta["trabajos"]} == {uno["id"], dos["id"]}
    assert cliente.get("/stickers/api/biblioteca").get_json()["disenos"] == []
    assert _marcas(app, diseno["id"]) == sorted([uno["id"], dos["id"]])
    assert not list((Path(app.instance_path) / "stickers_biblioteca").glob(f"{diseno['id']}*"))
    assert cliente.get(diseno["url_mini"]).status_code == 200

    _envejecer(_carpeta(app))
    _limpiar(cliente)
    estado = _abrir(cliente, uno["id"]).get_json()["estado"]
    calculo = _cuerpo(*estado["disenos"])["calculo"]
    datos = cliente.post("/stickers/api/calcular", json=calculo).get_json()
    assert datos["faltantes"] == [] and datos["total"] == 3
    assert cliente.post("/stickers/api/exportar/impresion", json=calculo).status_code == 200
    # Al volver a guardar queda registrada como temporal.
    _actualizar(cliente, uno, *estado["disenos"])
    assert _abrir(cliente, uno["id"]).get_json()["estado"]["disenos"][0]["temporal"]

    for trabajo in (uno, dos):
        cliente.delete(f"/stickers/api/trabajos/{trabajo['id']}")
    _envejecer(_carpeta(app))
    _limpiar(cliente)
    assert list(_carpeta(app).iterdir()) == []


def test_borrar_un_diseno_sin_uso_lo_borra_del_todo(cliente, app, usuario):  # noqa: F811
    diseno = _biblioteca(cliente)
    _crear(cliente, _tarjeta(_temporal(cliente)))
    assert cliente.get(f"/stickers/api/biblioteca/{diseno['id']}/trabajos").get_json()["trabajos"] == []
    respuesta = _borrar_biblioteca(cliente, diseno["id"]).get_json()
    assert respuesta == {"success": True, "temporal": False, "trabajos": []}
    assert cliente.get(diseno["url_mini"]).status_code == 404


def test_borrar_de_la_biblioteca_sigue_pidiendo_permiso(cliente, usuario):  # noqa: F811
    diseno = _biblioteca(cliente)
    _crear(cliente, _tarjeta(diseno))
    _como(usuario, 2, "Beto")
    assert _borrar_biblioteca(cliente, diseno["id"]).status_code == 403
    assert len(cliente.get("/stickers/api/biblioteca").get_json()["disenos"]) == 1


def test_un_trabajo_con_imagenes_faltantes_se_abre_y_se_puede_guardar(cliente, usuario):  # noqa: F811
    presente, borrado = _biblioteca(cliente), _biblioteca(cliente, figuras=2, nombre="copo.png")
    trabajo = _crear(cliente, _tarjeta(presente))
    # Se borra antes de que ningún trabajo guardado lo use.
    _borrar_biblioteca(cliente, borrado["id"])
    tarjetas = [_tarjeta(presente), _tarjeta(borrado, cantidad=4, ancho_mm=33)]
    respuesta = _actualizar(cliente, trabajo, *tarjetas).get_json()
    assert respuesta["faltantes"] == [borrado["id"]] and respuesta["trabajo"]["total"] == 3
    estado = _abrir(cliente, trabajo["id"]).get_json()["estado"]
    assert estado["disenos"][1]["ancho_mm"] == 33 and not estado["disenos"][1]["temporal"]
    calculo = _cuerpo(*estado["disenos"])["calculo"]
    assert "tarjeta 2, «copo.png»" in cliente.post(
        "/stickers/api/calcular", json=calculo).get_json()["bloqueo"]
    assert cliente.post("/stickers/api/exportar/impresion", json=calculo).status_code == 400


def test_si_faltan_todas_se_guarda_sin_miniatura(cliente, app, usuario):  # noqa: F811
    diseno = _temporal(cliente)
    trabajo = _crear(cliente, _tarjeta(diseno))
    otro = _tarjeta({**diseno, "id": "0" * 32})
    nuevo = _actualizar(cliente, trabajo, otro).get_json()["trabajo"]
    assert nuevo["total"] == 0 and nuevo["url_mini"] is None
    assert not (_carpeta_trabajos(app) / f"{trabajo['id']}.png").exists()


# --- Renombrar ----------------------------------------------------------------

def _renombrar(cliente, trabajo, nombre="Nuevo nombre", cliente_="Otro"):  # noqa: F811
    return cliente.patch(f"/stickers/api/trabajos/{trabajo['id']}",
                         json={"nombre": nombre, "cliente": cliente_})


def test_renombrar_solo_cambia_nombre_y_cliente(cliente, usuario):  # noqa: F811
    diseno = _temporal(cliente)
    primero = _crear(cliente, _tarjeta(diseno), nombre="Uno")
    _crear(cliente, _tarjeta(diseno), nombre="Dos")
    antes = _abrir(cliente, primero["id"]).get_json()
    renombrado = _renombrar(cliente, primero, "  Cumpleaños ", "Lía").get_json()["trabajo"]
    assert (renombrado["nombre"], renombrado["cliente"]) == ("Cumpleaños", "Lía")
    for campo in ("revision", "modificado", "modificado_por_nombre", "total", "url_mini"):
        assert renombrado[campo] == primero[campo], campo
    assert _abrir(cliente, primero["id"]).get_json()["estado"] == antes["estado"]
    assert [t["nombre"] for t in _lista(cliente)] == ["Dos", "Cumpleaños"]  # mismo orden
    assert [t["nombre"] for t in _lista(cliente, "cumpleanos")] == ["Cumpleaños"]


def test_guardar_despues_no_revierte_el_nombre(cliente, usuario):  # noqa: F811
    diseno = _temporal(cliente)
    abierto = _crear(cliente, _tarjeta(diseno), nombre="Viejo", cliente_="Sol")
    _renombrar(cliente, abierto, "Nuevo", "Luna")
    # Otro equipo guarda con el nombre que tenía en pantalla: no hay conflicto ni se revierte.
    guardado = _actualizar(cliente, abierto, _tarjeta(diseno, cantidad=8), cliente_="Sol")
    trabajo = guardado.get_json()["trabajo"]
    assert guardado.status_code == 200
    assert (trabajo["nombre"], trabajo["cliente"], trabajo["total"]) == ("Nuevo", "Luna", 8)
    # Con conflicto se informa el nombre actual.
    conflicto = _actualizar(cliente, abierto, _tarjeta(diseno)).get_json()
    assert (conflicto["nombre"], conflicto["cliente"]) == ("Nuevo", "Luna")


def test_renombra_el_creador_un_administrador_o_quien_lo_guardo(cliente, usuario):  # noqa: F811
    diseno = _temporal(cliente)
    trabajo = _crear(cliente, _tarjeta(diseno))
    _como(usuario, 2, "Beto")
    assert not _lista(cliente)[0]["puede_renombrar"]
    assert _renombrar(cliente, trabajo).status_code == 403
    assert _lista(cliente)[0]["nombre"] == "Pedido"
    _actualizar(cliente, trabajo, _tarjeta(diseno))  # ahora es quien lo guardó
    assert _lista(cliente)[0]["puede_renombrar"] and not _lista(cliente)[0]["puede_eliminar"]
    assert _renombrar(cliente, trabajo, "De Beto").status_code == 200
    _como(usuario, 1, "Ana")
    assert _renombrar(cliente, trabajo, "De Ana").status_code == 200
    _como(usuario, 3, "Jefa", "Administrador")
    assert _renombrar(cliente, trabajo, "De la jefa").status_code == 200


def test_renombrar_valida_y_avisa_si_no_existe(cliente, usuario):  # noqa: F811
    trabajo = _crear(cliente, _tarjeta(_temporal(cliente)))
    assert _renombrar(cliente, trabajo, "   ").status_code == 400
    assert _renombrar(cliente, {"id": "0" * 32}).status_code == 404


# --- Versiones anteriores -----------------------------------------------------

def _a_version_1(app, id_trabajo, **cambios):  # noqa: F811
    ficha = _carpeta_trabajos(app) / f"{id_trabajo}.json"
    datos = json.loads(ficha.read_text())
    datos["version"] = 1
    del datos["estado"]["version"]
    datos["estado"]["disenos"][0].update(cambios)
    ficha.write_text(json.dumps(datos))
    return ficha


@pytest.mark.parametrize("antes, despues", [
    ({"forma": "redondeado", "radio_esquina_mm": 5}, ("rectangulo", 5)),
    ({"forma": "rectangulo", "radio_esquina_mm": 3}, ("rectangulo", 0)),
    ({"forma": "circulo", "radio_esquina_mm": 3}, ("circulo", 0)),
])
def test_un_trabajo_antiguo_se_abre_migrado(cliente, app, usuario, antes, despues):  # noqa: F811
    trabajo = _crear(cliente, _tarjeta(_temporal(cliente)))
    ficha = _a_version_1(app, trabajo["id"], **antes)
    abierto = _abrir(cliente, trabajo["id"]).get_json()
    assert abierto["version"] == abierto["estado"]["version"] == 2
    tarjeta = abierto["estado"]["disenos"][0]
    assert (tarjeta["forma"], tarjeta["radio_esquina_mm"]) == despues
    assert json.loads(ficha.read_text())["version"] == 1  # abrirlo no lo reescribe
    _actualizar(cliente, trabajo, tarjeta)
    assert json.loads(ficha.read_text())["version"] == 2


def test_guardar_desde_una_pantalla_anterior_migra(cliente, usuario):  # noqa: F811
    cuerpo = _cuerpo(_tarjeta(_temporal(cliente), forma="redondeado", radio_esquina_mm=6))
    del cuerpo["estado"]["version"], cuerpo["calculo"]["version"]
    trabajo = cliente.post("/stickers/api/trabajos", json=cuerpo).get_json()["trabajo"]
    estado = _abrir(cliente, trabajo["id"]).get_json()["estado"]
    assert estado["version"] == 2
    assert (estado["disenos"][0]["forma"], estado["disenos"][0]["radio_esquina_mm"]) == ("rectangulo", 6)
