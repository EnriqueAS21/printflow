import io
import os
from datetime import datetime
from pathlib import Path

from flask import Blueprint, current_app, g, jsonify, render_template, request, send_file, url_for

from config import db
from modelos.bitacora import registrar
from servicios.permisos import permiso_requerido
from servicios.stickers import (
    Hoja,
    acomodar,
    agrupar_pliegos_identicos,
    area_util,
    posiciones_marcas,
)
from servicios.stickers import biblioteca, limites, presets, solicitud, trabajos
from servicios.stickers import plantillas
from servicios.stickers.corte import _sufijo_hojas, archivos_corte, generar_pdf_corte, pdf_corte_signmaster
from servicios.stickers.disenos import MM_POR_PULGADA, detalle_resolucion
from servicios.stickers.exportar import generar_pdf_impresion, ubicar
from servicios.stickers.geometria import agrupar_pliegos_impresos, capacidad
from servicios.stickers.miniatura import miniatura_hoja
from servicios.stickers.previsualizacion import svg_previsualizacion
from servicios.stickers.separar import nombre_figura, separar_figuras
from servicios.stickers.trazos import area_de_corte, usa_sangrado
from servicios.stickers.unidades import cm
from servicios.stickers.plantillas import combinar_con_plantilla, guardar_plantilla

stickers_bp = Blueprint('stickers', __name__)

DPI_SUGERIDO = 300.0
TIPOS_EXPORTACION = ('impresion', 'corte')


def _error(mensaje, codigo=400):
    return jsonify({'success': False, 'error': mensaje}), codigo


@stickers_bp.before_request
def _limite_de_subida():
    """Solo la subida de diseños admite envíos grandes; el resto usa el límite general."""
    if request.endpoint in ('stickers.subir_biblioteca', 'stickers.subir_temporales'):
        request.max_content_length = limites.MAX_BYTES_PETICION


@stickers_bp.errorhandler(413)
def _envio_demasiado_grande(_error_http):
    enviado = request.content_length
    maximo = request.max_content_length
    if enviado and maximo:
        return _error(
            f'El envío pesa {limites.en_mb(enviado)}; el límite es {limites.en_mb(maximo)}.', 413
        )
    return _error('El archivo supera el límite de subida.', 413)


def _raiz():
    return Path(current_app.instance_path) / 'stickers_biblioteca'


def _raiz_temporales():
    return Path(current_app.instance_path) / 'acomodo' / 'temporales'


def _raices():
    """Carpetas donde puede estar un diseño de un trabajo."""
    return _raiz(), _raiz_temporales()


def _raiz_trabajos():
    return Path(current_app.instance_path) / 'acomodo' / 'trabajos'


def _raiz_presets():
    return Path(current_app.instance_path) / 'acomodo' / 'presets'


def _carpeta_plantillas():
    return Path(current_app.instance_path) / 'stickers_plantillas'


def _id_usuario():
    return g.usuario.id_usuario


def _registrar(accion, detalle):
    """La bitácora no debe impedir la descarga si falla la base de datos."""
    try:
        registrar(accion, detalle=detalle)
        db.session.commit()
    except Exception:
        current_app.logger.exception('No se pudo registrar %s en la bitácora.', accion)
        try:
            db.session.rollback()
        except Exception:
            pass


def _json():
    datos = request.get_json(silent=True)
    if not isinstance(datos, dict):
        raise ValueError('El cuerpo de la petición debe ser un objeto JSON.')
    return datos


def _mm(valor):
    return round(float(valor), 3)


class _Acomodo:
    def __init__(self, datos):
        self.tipo = solicitud.tipo_trabajo(datos)
        self.nombre_trabajo = solicitud.nombre_trabajo(datos)
        self.disenos = solicitud.resolver_disenos(datos, *_raices())
        # Calcular y exportar cuentan como uso de las imágenes temporales.
        biblioteca.usar_temporales(_raiz_temporales(), self.disenos)
        datos, self.faltantes = solicitud.separar_faltantes(datos, self.disenos)
        slug = solicitud.plantilla_solicitada(datos)
        self.plantilla = plantillas.obtener_plantilla(_carpeta_plantillas(), slug) if slug is not None else None
        self.plantilla_slug = slug
        self.ruta_plantilla = _carpeta_plantillas() / f'{slug}.pdf' if slug is not None else None
        if self.ruta_plantilla is not None and not self.ruta_plantilla.is_file():
            raise LookupError(f'No existe el PDF de la plantilla {slug!r}.')
        (self.hoja, self.marcas, self.stickers, self.ajustes,
         self.separacion, self.rellenar, self.area, self.ocultar_gris) = solicitud.parsear(
             datos, self.disenos, self.plantilla,
             permitir_sin_disenos=bool(self.faltantes),
         )
        self.incluir_marcas = solicitud.incluir_marcas_corte(datos)
        self.resultado = acomodar(
            self.hoja, self.marcas, self.stickers, self.separacion, self.rellenar,
            area=self.area,
        )
        self.avisos_detalle = (
            self._avisos_plantilla()
            + self._avisos_faltantes()
            + self._avisos_no_caben()
            + self._avisos_resolucion()
            + solicitud.avisos_detallados(
                self.ajustes, self.separacion, self.disenos, self.stickers
            )
        )

    def area_para_acomodar(self):
        return self.area or area_util(self.hoja, self.marcas)

    def _avisos_plantilla(self):
        if self.ruta_plantilla is None or not plantillas.para_imprimir(self.ruta_plantilla)[1]:
            return []
        return [{'texto': plantillas.AVISO_TEXTO_ID, 'tarjeta': None, 'ids': []}]

    def _avisos_faltantes(self):
        return [
            {'texto': f"Tarjeta {f['tarjeta']} «{f['nombre']}»: falta su imagen.",
             'tarjeta': None, 'ids': [f['id']]}  # la tarjeta ya lo explica
            for f in self.faltantes
        ]

    def _avisos_no_caben(self):
        x0, y0, x1, y1 = self.area_para_acomodar()
        area = f'{cm(x1 - x0, 1)} × {cm(y1 - y0, 1)} cm'
        medidas = {s.id_diseno: s for s in self.stickers}
        avisos = []
        for id_diseno in self.resultado.no_caben:
            s = medidas[id_diseno]
            avisos.append({
                'texto': (
                    f'{self.disenos[id_diseno].nombre}: no cabe en el área para acomodar '
                    f'({cm(s.ancho_mm, 1)} × {cm(s.alto_mm, 1)} cm en {area}); se omitió.'
                ),
                'tarjeta': f'No cabe en el área para acomodar ({area}); se omitió.',
                'ids': [id_diseno],
            })
        return avisos

    def _avisos_resolucion(self):
        avisos = []
        for sticker in self.stickers:
            info = self.disenos[sticker.id_diseno]
            ajuste = self.ajustes[sticker.id_diseno]
            ubic = ubicar(info, sticker.ancho_mm, sticker.alto_mm, sticker.forma, ajuste)
            detalle = detalle_resolucion(info, ubic)
            if detalle:
                avisos.append({
                    'texto': f'El diseño {info.nombre!r} {detalle}',
                    'tarjeta': detalle[0].upper() + detalle[1:],
                    'ids': [sticker.id_diseno],
                })
        return avisos

    def _capacidad(self, hoja, sticker):
        return capacidad(
            hoja, self.marcas, sticker.ancho_mm, sticker.alto_mm, self.separacion, self.area
        )

    def caben_por_hoja(self):
        """Con un diseño, los que admite la hoja; con varios, los de la más llena."""
        if len(self.stickers) == 1:
            return self._capacidad(self.hoja, self.stickers[0]), ''
        detalle = 'en la hoja más llena' if self.stickers else ''
        return self.resultado.por_pliego_max, detalle

    def aprovechamiento(self):
        """% del área para acomodar que ocupan los cortes en la hoja más llena."""
        x0, y0, x1, y1 = self.area_para_acomodar()
        disponible = (x1 - x0) * (y1 - y0)
        if not self.resultado.pliegos or disponible <= 0:
            return None
        superficies = {}

        def superficie(col):
            if col.id_diseno not in superficies:
                superficies[col.id_diseno] = area_de_corte(
                    col, self.ajustes[col.id_diseno], self.disenos[col.id_diseno])
            return superficies[col.id_diseno]

        ocupado = max(
            sum(superficie(c) for c in pliego.colocaciones) for pliego in self.resultado.pliegos
        )
        return round(100 * ocupado / disponible)

    def sugerencia_de_orientacion(self):
        """Solo si girar la hoja mejora el resultado; con plantilla la orientación es fija."""
        if self.tipo != 'sin_corte' or not self.stickers or self.hoja.ancho_mm == self.hoja.alto_mm:
            return None
        girada = self.hoja.girada()
        nombre = 'horizontal' if girada.ancho_mm > girada.alto_mm else 'vertical'
        if len(self.stickers) == 1:
            antes = self._capacidad(self.hoja, self.stickers[0])
            despues = self._capacidad(girada, self.stickers[0])
            if despues <= antes:
                return None
            texto = f'En {nombre} caben {despues} por hoja en vez de {antes}'
        else:
            otro = acomodar(girada, self.marcas, self.stickers, self.separacion, self.rellenar)
            antes, hojas = self.resultado.total, len(self.resultado.pliegos)
            if otro.total > antes:
                texto = f'En {nombre} caben {otro.total} stickers en vez de {antes}'
            elif otro.total == antes and len(otro.pliegos) < hojas:
                n = len(otro.pliegos)
                salen = 'sale 1 hoja' if n == 1 else f'salen {n} hojas'
                texto = f'En {nombre} {salen} en vez de {hojas}'
            else:
                return None
        return {'orientacion': nombre, 'texto': texto}

    def detalle(self, tipo):
        return f'{tipo}: {self.resultado.total} stickers, {len(self.resultado.pliegos)} hojas'


def _preparar_acomodo():
    """Devuelve (acomodo, None) o (None, respuesta de error)."""
    try:
        return _Acomodo(_json()), None
    except LookupError as exc:
        return None, _error(str(exc), 404)
    except ValueError as exc:
        return None, _error(str(exc), 400)


def _archivos_corte(acomodo):
    return archivos_corte(
        acomodo.hoja, acomodo.marcas, acomodo.resultado, acomodo.ajustes, acomodo.incluir_marcas,
        acomodo.disenos,
    )


@stickers_bp.route('/')
@permiso_requerido('stickers.usar')
def index():
    return render_template(
        'stickers/index.html',
        signcut_configurado=bool(current_app.config.get('CARPETA_SIGNCUT')),
        max_bytes=limites.MAX_BYTES_ARCHIVO,
        max_mb=limites.MAX_ARCHIVO_MB,
    )


@stickers_bp.route('/api/plantillas', methods=['GET'])
@permiso_requerido('stickers.usar')
def listar_plantillas():
    return jsonify({'success': True, 'plantillas': plantillas.listar_plantillas(_carpeta_plantillas())})


@stickers_bp.route('/api/plantillas', methods=['POST'])
@permiso_requerido('stickers.usar')
def subir_plantilla():
    archivo = request.files.get('archivo')
    nombre = request.form.get('nombre', '').strip()
    hoja_fisica = request.form.get('hoja_fisica', 'carta')
    if archivo is None or not archivo.filename:
        return _error('Selecciona un archivo PDF de plantilla.')
    if not nombre:
        return _error('Escribe un nombre para la plantilla.')
    try:
        guardada = guardar_plantilla(
            _carpeta_plantillas(), archivo.read(), nombre, hoja_fisica=hoja_fisica,
            template_id=request.form.get('template_id'),
            hoja_ancho_mm=request.form.get('hoja_ancho_mm'),
            hoja_alto_mm=request.form.get('hoja_alto_mm'),
        )
    except ValueError as exc:
        return _error(str(exc))
    return jsonify({'success': True, 'plantilla': guardada})


@stickers_bp.route('/api/plantillas/<slug>/area', methods=['POST'])
@permiso_requerido('stickers.usar')
def corregir_area_plantilla(slug):
    datos = request.get_json(silent=True)
    if not isinstance(datos, dict):
        return _error('El cuerpo de la petición debe ser un objeto JSON.')
    try:
        area = [datos[nombre] for nombre in ('x0', 'y0', 'x1', 'y1')]
        plantilla = plantillas.actualizar_area(_carpeta_plantillas(), slug, area)
    except LookupError as exc:
        return _error(str(exc), 404)
    except (ValueError, KeyError) as exc:
        return _error(str(exc))
    return jsonify({'success': True, 'plantilla': plantilla})


@stickers_bp.route('/api/plantillas/<slug>/template-id', methods=['POST'])
@permiso_requerido('stickers.usar')
def cambiar_template_id(slug):
    try:
        datos = _json()
        plantilla = plantillas.actualizar_template_id(
            _carpeta_plantillas(), slug, datos['template_id']
        )
    except LookupError as exc:
        # KeyError también es LookupError: falta el campo, no la plantilla.
        if isinstance(exc, KeyError):
            return _error('Falta el Template ID.')
        return _error(str(exc), 404)
    except ValueError as exc:
        return _error(str(exc))
    return jsonify({'success': True, 'plantilla': plantilla})


@stickers_bp.route('/api/plantillas/<slug>', methods=['DELETE'])
@permiso_requerido('stickers.usar')
def eliminar_plantilla(slug):
    try:
        plantillas.borrar_plantilla(_carpeta_plantillas(), slug)
    except LookupError as exc:
        return _error(str(exc), 404)
    except ValueError as exc:
        return _error(str(exc))
    return jsonify({'success': True})


def _diseno_json(registro, temporal=False):
    dpi = registro.get('dpi') or DPI_SUGERIDO
    ocultas = ('ruta', 'sha256', 'sugerido_mm', 'trabajos')
    datos = {clave: valor for clave, valor in registro.items() if clave not in ocultas}
    # Las figuras separadas proponen la medida que tenían en su diseño original.
    medidas = registro.get('sugerido_mm') or [
        registro[clave] / dpi * MM_POR_PULGADA for clave in ('ancho_px', 'alto_px')
    ]
    datos['ancho_mm'], datos['alto_mm'] = (round(min(1000.0, max(5.0, v)), 1) for v in medidas)
    datos['url_mini'] = url_for('stickers.miniatura_biblioteca', id_diseno=registro['id'])
    datos['temporal'] = temporal
    return datos


@stickers_bp.route('/api/biblioteca', methods=['GET'])
@permiso_requerido('stickers.usar')
def listar_biblioteca():
    try:
        registros = biblioteca.listar(
            _raiz(), request.args.get('buscar', ''), request.args.get('orden', 'reciente')
        )
    except ValueError as exc:
        return _error(str(exc))
    return jsonify({'success': True, 'disenos': [_diseno_json(r) for r in registros]})


@stickers_bp.route('/api/biblioteca', methods=['POST'])
@permiso_requerido('stickers.usar')
def subir_biblioteca():
    def guardar(datos, nombre):
        return _diseno_json(biblioteca.agregar(
            _raiz(), datos, nombre, _id_usuario(), getattr(g.usuario, 'nombre', None)
        ))

    return _subir_archivos(guardar)


@stickers_bp.route('/api/temporales', methods=['POST'])
@permiso_requerido('stickers.usar')
def subir_temporales():
    """Imágenes arrastradas a un trabajo: no entran en la biblioteca."""
    def guardar(datos, nombre):
        registro = biblioteca.agregar_temporal(
            _raiz_temporales(), datos, nombre, _id_usuario(), getattr(g.usuario, 'nombre', None)
        )
        return _diseno_json(registro, temporal=True)

    return _subir_archivos(guardar)


def _subir_archivos(guardar):
    """Guarda cada archivo del envío; los que fallan se informan sin detener los demás."""
    archivos = [a for a in request.files.getlist('archivos') if a and a.filename]
    if not archivos:
        return _error('Selecciona al menos un archivo PNG, JPG o PDF.')
    agregados, errores = [], []
    for archivo in archivos:
        nombre = os.path.basename(archivo.filename.replace('\\', '/'))
        peso = archivo.stream.seek(0, os.SEEK_END)
        archivo.stream.seek(0)
        if peso > limites.MAX_BYTES_ARCHIVO:  # sin leerlo a memoria
            errores.append({'nombre': nombre, 'error': limites.mensaje_peso(nombre, peso)})
            continue
        try:
            agregados.append(guardar(archivo.read(), nombre))
        except ValueError as exc:
            errores.append({'nombre': nombre, 'error': str(exc)})
    return jsonify({'success': True, 'agregados': agregados, 'errores': errores})


@stickers_bp.route('/api/biblioteca/<id_diseno>', methods=['PATCH'])
@permiso_requerido('stickers.usar')
def renombrar_biblioteca(id_diseno):
    datos = request.get_json(silent=True)
    if not isinstance(datos, dict):
        return _error('El cuerpo de la petición debe ser un objeto JSON.')
    try:
        registro = biblioteca.renombrar(_raiz(), id_diseno, datos.get('nombre'))
    except LookupError as exc:
        return _error(str(exc), 404)
    except ValueError as exc:
        return _error(str(exc))
    return jsonify({'success': True, 'diseno': _diseno_json(registro)})


@stickers_bp.route('/api/biblioteca/<id_diseno>', methods=['DELETE'])
@permiso_requerido('stickers.usar')
def borrar_biblioteca(id_diseno):
    try:
        registro = biblioteca.leer(_raiz(), id_diseno)
    except LookupError as exc:
        return _error(str(exc), 404)
    if registro.get('subido_por') != _id_usuario() and g.usuario.rol != 'Administrador':
        return _error('Solo quien subió el diseño o un administrador puede borrarlo.', 403)
    try:
        usan = trabajos.borrar_de_biblioteca(
            _raiz_trabajos(), _raiz(), _raiz_temporales(), id_diseno
        )
    except LookupError as exc:
        return _error(str(exc), 404)
    # Si lo usaban trabajos guardados, el archivo sigue como imagen temporal de ellos.
    return jsonify({'success': True, 'temporal': bool(usan), 'trabajos': _referencias(usan)})


def _referencias(registros):
    return [{c: r.get(c) for c in ('id', 'nombre', 'cliente')} for r in registros]


@stickers_bp.route('/api/biblioteca/<id_diseno>/trabajos')
@permiso_requerido('stickers.usar')
def trabajos_de_diseno(id_diseno):
    """Trabajos guardados que usan un diseño, para avisar antes de borrarlo."""
    try:
        biblioteca.leer(_raiz(), id_diseno)
    except LookupError as exc:
        return _error(str(exc), 404)
    usan = trabajos.que_usan(_raiz_trabajos(), id_diseno)
    return jsonify({'success': True, 'trabajos': _referencias(usan)})


@stickers_bp.route('/api/biblioteca/<id_diseno>/miniatura')
@permiso_requerido('stickers.usar')
def miniatura_biblioteca(id_diseno):
    """Miniatura de un diseño de la biblioteca o temporal (la URL no cambia al guardarlo)."""
    for raiz in _raices():
        try:
            ruta = biblioteca.ruta_miniatura(raiz, id_diseno)
        except LookupError as exc:
            error = str(exc)
            continue
        biblioteca.usar_temporales(_raiz_temporales(), [id_diseno])
        return send_file(ruta, mimetype='image/png', max_age=86400)
    return _error(error, 404)


@stickers_bp.route('/api/biblioteca/<id_diseno>/vista')
@permiso_requerido('stickers.usar')
def vista_biblioteca(id_diseno):
    """Imagen ligera (máximo 1200 px) para la vista previa."""
    for raiz in _raices():
        try:
            ruta = biblioteca.ruta_vista(raiz, id_diseno)
        except LookupError as exc:
            error = str(exc)
            continue
        biblioteca.usar_temporales(_raiz_temporales(), [id_diseno])
        return send_file(ruta, mimetype='image/png', max_age=86400)
    return _error(error, 404)


def _buscar_diseno(id_diseno):
    for raiz in _raices():
        try:
            return biblioteca.obtener(raiz, id_diseno)
        except LookupError as exc:
            error = exc
    raise error


@stickers_bp.route('/api/disenos/<id_diseno>/separar', methods=['POST'])
@permiso_requerido('stickers.usar')
def separar_diseno(id_diseno):
    """Crea una imagen temporal por cada contorno de corte de una silueta."""
    try:
        ajustes = solicitud.parsear_separacion(_json())
        original = _buscar_diseno(id_diseno)
        biblioteca.usar_temporales(_raiz_temporales(), [id_diseno])
        figuras = separar_figuras(original, **ajustes)
    except LookupError as exc:
        return _error(str(exc), 404)
    except ValueError as exc:
        return _error(str(exc))
    creadas = []
    for numero, figura in enumerate(figuras, start=1):
        registro = biblioteca.agregar_temporal(
            _raiz_temporales(), figura.png, nombre_figura(original.nombre, numero),
            _id_usuario(), getattr(g.usuario, 'nombre', None), sugerido_mm=figura.dibujo_mm,
            derivado=figura.derivado,
        )
        creadas.append({
            **_diseno_json(registro, temporal=True),
            # Medidas de la tarjeta: tamaño final del corte.
            'ancho_mm': _mm(figura.ancho_mm),
            'alto_mm': _mm(figura.alto_mm),
            'dibujo_mm': [_mm(v) for v in figura.dibujo_mm],
        })
    return jsonify({'success': True, 'figuras': creadas})


@stickers_bp.route('/api/temporales/consultar', methods=['POST'])
@permiso_requerido('stickers.usar')
def consultar_temporales():
    try:
        ids = solicitud.parsear_ids(_json())
    except ValueError as exc:
        return _error(str(exc))
    biblioteca.usar_temporales(_raiz_temporales(), ids)  # abrir un trabajo cuenta como uso
    disenos = []
    for id_diseno in ids:
        try:
            registro = biblioteca.leer(_raiz_temporales(), id_diseno)
        except LookupError:
            continue
        disenos.append(_diseno_json(registro, temporal=True))
    return jsonify({'success': True, 'disenos': disenos})


@stickers_bp.route('/api/temporales/descartar', methods=['POST'])
@permiso_requerido('stickers.usar')
def descartar_temporales():
    """Borra imágenes temporales; nunca toca la biblioteca ni las de un trabajo guardado."""
    try:
        ids = solicitud.parsear_ids(_json())
    except ValueError as exc:
        return _error(str(exc))
    for id_diseno in ids:
        try:
            biblioteca.descartar_temporal(_raiz_temporales(), id_diseno)
        except LookupError:
            continue
    return jsonify({'success': True})


@stickers_bp.route('/api/temporales/limpiar', methods=['POST'])
@permiso_requerido('stickers.usar')
def limpiar_temporales():
    """La pide la pantalla al abrirse, después de registrar el uso de su trabajo."""
    borradas = biblioteca.limpiar_temporales(_raiz_temporales())
    return jsonify({'success': True, 'borradas': len(borradas)})


@stickers_bp.route('/api/temporales/<id_diseno>/guardar', methods=['POST'])
@permiso_requerido('stickers.usar')
def guardar_temporal(id_diseno):
    try:
        registro = biblioteca.guardar_temporal(
            _raiz_temporales(), _raiz(), id_diseno,
            _id_usuario(), getattr(g.usuario, 'nombre', None),
        )
    except LookupError as exc:
        return _error(str(exc), 404)
    return jsonify({'success': True, 'diseno': _diseno_json(registro)})


def _puede_eliminar(registro):
    return registro.get('creado_por') == _id_usuario() or g.usuario.rol == 'Administrador'


def _puede_renombrar(registro):
    return _puede_eliminar(registro) or registro.get('modificado_por') == _id_usuario()


def _trabajo_json(registro):
    """Datos de un trabajo guardado para la lista y la barra, sin sus tarjetas."""
    datos = {
        clave: registro.get(clave) for clave in (
            'id', 'nombre', 'cliente', 'revision', 'total', 'creado', 'creado_por_nombre',
            'modificado', 'modificado_por_nombre',
        )
    }
    datos['puede_eliminar'] = _puede_eliminar(registro)
    datos['puede_renombrar'] = _puede_renombrar(registro)
    try:
        trabajos.ruta_miniatura(_raiz_trabajos(), registro['id'])
        datos['url_mini'] = url_for(
            'stickers.miniatura_trabajo', id_trabajo=registro['id'], v=registro.get('revision'),
        )
    except LookupError:
        datos['url_mini'] = None
    return datos


def _miniatura_de(acomodo):
    """Hoja 1 en pequeño; que falle no impide guardar el trabajo."""
    if not acomodo.resultado.total:
        return None
    try:
        return miniatura_hoja(
            acomodo.hoja, acomodo.resultado.pliegos[0], acomodo.disenos, acomodo.ajustes
        )
    except Exception:
        current_app.logger.exception('No se pudo crear la miniatura del trabajo.')
        return None


def _guardar_trabajo(id_trabajo=None):
    try:
        datos = _json()
        if id_trabajo is None:  # al actualizar se conservan nombre y cliente
            trabajos.validar_nombres(datos.get('nombre'), datos.get('cliente'))
        estado = trabajos.limpiar_estado(datos.get('estado'))
        calculo = datos.get('calculo')
        if not isinstance(calculo, dict) or not isinstance(calculo.get('disenos'), list) or [
            d.get('id') if isinstance(d, dict) else None for d in calculo['disenos']
        ] != [d['id'] for d in estado['disenos']]:
            raise ValueError('El cálculo no corresponde a las tarjetas del trabajo.')
        if (solicitud.tipo_trabajo(calculo) == 'con_corte'
                and solicitud.plantilla_solicitada(calculo) is None):
            raise ValueError('Elige una plantilla antes de guardar.')
        acomodo = _Acomodo(calculo)  # solo se guarda un acomodo que se puede calcular
        medidas = {str(s.id_diseno): s for s in acomodo.stickers}
        for diseno in estado['disenos']:
            id_diseno = diseno['id']
            if id_diseno not in medidas:
                continue  # falta su imagen: se conserva tal como está la tarjeta
            diseno['temporal'] = _es_temporal(id_diseno)
            # Con candado, la medida calculada por el servidor es la que se guarda.
            ancla = acomodo.ajustes[id_diseno].ancla
            if ancla:
                ancho = round(medidas[id_diseno].ancho_mm, 2)
                alto = round(medidas[id_diseno].alto_mm, 2)
                diseno.update(ancho_mm=ancho, alto_mm=alto, ancla=ancla)
                if ancho > 0:
                    diseno['proporcion'] = alto / ancho
        registro = trabajos.guardar(
            _raiz_trabajos(), _raiz_temporales(), estado, datos.get('nombre'),
            datos.get('cliente'), acomodo.resultado.total, _miniatura_de(acomodo),
            _id_usuario(), getattr(g.usuario, 'nombre', None),
            id_trabajo=id_trabajo, revision=datos.get('revision'),
        )
    except trabajos.Conflicto as exc:
        return jsonify({
            'success': False, 'codigo': 'conflicto', 'error': str(exc),
            **{c: exc.registro.get(c) for c in (
                'revision', 'nombre', 'cliente', 'modificado', 'modificado_por_nombre')},
        }), 409
    except trabajos.TrabajoInexistente as exc:
        return jsonify({
            'success': False, 'codigo': 'trabajo_inexistente', 'error': str(exc),
        }), 404
    except LookupError as exc:
        return _error(str(exc), 404)
    except ValueError as exc:
        return _error(str(exc))
    return jsonify({
        'success': True,
        'trabajo': _trabajo_json(registro),
        'faltantes': [falta['id'] for falta in acomodo.faltantes],
    })


def _es_temporal(id_diseno):
    try:
        biblioteca.leer(_raiz_temporales(), id_diseno)
    except LookupError:
        return False
    return True


@stickers_bp.route('/api/trabajos', methods=['GET'])
@permiso_requerido('stickers.usar')
def listar_trabajos():
    registros = trabajos.listar(_raiz_trabajos(), request.args.get('buscar', ''))
    return jsonify({'success': True, 'trabajos': [_trabajo_json(r) for r in registros]})


@stickers_bp.route('/api/trabajos', methods=['POST'])
@permiso_requerido('stickers.usar')
def crear_trabajo():
    return _guardar_trabajo()


@stickers_bp.route('/api/trabajos/<id_trabajo>', methods=['PUT'])
@permiso_requerido('stickers.usar')
def actualizar_trabajo(id_trabajo):
    return _guardar_trabajo(id_trabajo)


@stickers_bp.route('/api/trabajos/<id_trabajo>', methods=['GET'])
@permiso_requerido('stickers.usar')
def abrir_trabajo(id_trabajo):
    try:
        registro = trabajos.leer(_raiz_trabajos(), id_trabajo)
    except LookupError as exc:
        return _error(str(exc), 404)
    estado = registro['estado']
    # Abrirlo cuenta como uso de sus imágenes temporales.
    biblioteca.usar_temporales(_raiz_temporales(), trabajos.ids_de(registro))
    for diseno in estado['disenos']:
        diseno['url_mini'] = url_for('stickers.miniatura_biblioteca', id_diseno=diseno['id'])
    return jsonify({
        'success': True, 'trabajo': _trabajo_json(registro),
        'version': registro.get('version'), 'estado': estado,
    })


@stickers_bp.route('/api/trabajos/<id_trabajo>', methods=['PATCH'])
@permiso_requerido('stickers.usar')
def renombrar_trabajo(id_trabajo):
    try:
        datos = _json()
        registro = trabajos.leer(_raiz_trabajos(), id_trabajo)
        if not _puede_renombrar(registro):
            return _error(
                'Solo quien creó o guardó el trabajo, o un administrador, puede renombrarlo.', 403
            )
        registro = trabajos.renombrar(
            _raiz_trabajos(), id_trabajo, datos.get('nombre'), datos.get('cliente')
        )
    except LookupError as exc:
        return _error(str(exc), 404)
    except ValueError as exc:
        return _error(str(exc))
    return jsonify({'success': True, 'trabajo': _trabajo_json(registro)})


@stickers_bp.route('/api/trabajos/<id_trabajo>', methods=['DELETE'])
@permiso_requerido('stickers.usar')
def eliminar_trabajo(id_trabajo):
    try:
        registro = trabajos.leer(_raiz_trabajos(), id_trabajo)
        if not _puede_eliminar(registro):
            return _error('Solo quien creó el trabajo o un administrador puede eliminarlo.', 403)
        trabajos.eliminar(_raiz_trabajos(), _raiz_temporales(), id_trabajo)
    except LookupError as exc:
        return _error(str(exc), 404)
    return jsonify({'success': True})


@stickers_bp.route('/api/trabajos/<id_trabajo>/miniatura')
@permiso_requerido('stickers.usar')
def miniatura_trabajo(id_trabajo):
    try:
        ruta = trabajos.ruta_miniatura(_raiz_trabajos(), id_trabajo)
    except LookupError as exc:
        return _error(str(exc), 404)
    return send_file(ruta, mimetype='image/png', max_age=86400)


def _preset_json(registro):
    incluido = bool(registro.get('incluido'))
    return {
        'id': registro['id'], 'nombre': registro['nombre'], 'ajustes': registro['ajustes'],
        'puede_eliminar': not incluido and (
            registro.get('creado_por') == _id_usuario() or g.usuario.rol == 'Administrador'
        ),
    }


@stickers_bp.route('/api/presets', methods=['GET'])
@permiso_requerido('stickers.usar')
def listar_presets():
    registros = presets.listar(_raiz_presets())
    return jsonify({'success': True, 'presets': [_preset_json(r) for r in registros]})


@stickers_bp.route('/api/presets', methods=['POST'])
@permiso_requerido('stickers.usar')
def guardar_preset():
    try:
        datos = _json()
        registro = presets.guardar(
            _raiz_presets(), datos.get('nombre'), datos.get('ajustes'),
            _id_usuario(), getattr(g.usuario, 'nombre', None),
        )
    except ValueError as exc:
        return _error(str(exc))
    return jsonify({'success': True, 'preset': _preset_json(registro)})


@stickers_bp.route('/api/presets/<id_preset>', methods=['DELETE'])
@permiso_requerido('stickers.usar')
def eliminar_preset(id_preset):
    try:
        registro = presets.leer(_raiz_presets(), id_preset)
        if not _preset_json(registro)['puede_eliminar']:
            return _error('Solo quien creó el preset o un administrador puede eliminarlo.', 403)
        presets.eliminar(_raiz_presets(), id_preset)
    except LookupError as exc:
        return _error(str(exc), 404)
    return jsonify({'success': True})


@stickers_bp.route('/api/calcular', methods=['POST'])
@permiso_requerido('stickers.usar')
def calcular():
    acomodo, error = _preparar_acomodo()
    if error:
        return error
    r = acomodo.resultado
    grupos = agrupar_pliegos_identicos(r)
    try:
        # La vista recorre las hojas que se imprimen distinto; el corte, las que se cortan distinto.
        vistas = _vistas(acomodo, agrupar_pliegos_impresos(r))
        aprovechamiento = acomodo.aprovechamiento()
    except ValueError as exc:
        return _error(str(exc))
    caben, caben_detalle = acomodo.caben_por_hoja()
    sugerencia = acomodo.sugerencia_de_orientacion()
    return jsonify({
        'success': True,
        'hoja': {'ancho_mm': acomodo.hoja.ancho_mm, 'alto_mm': acomodo.hoja.alto_mm},
        'area_util': [_mm(v) for v in acomodo.area_para_acomodar()],
        'plantilla_area': [_mm(v) for v in acomodo.area] if acomodo.area is not None else None,
        'marcas': [[_mm(v) for v in rect] for rect in posiciones_marcas(acomodo.hoja, acomodo.marcas)],
        'pliegos': [
            {
                'numero': pliego.numero,
                'colocaciones': [
                    {
                        'id_diseno': col.id_diseno,
                        'x_mm': _mm(col.x_mm),
                        'y_mm': _mm(col.y_mm),
                        'ancho_mm': _mm(col.ancho_mm),
                        'alto_mm': _mm(col.alto_mm),
                        'forma': col.forma,
                    }
                    for col in pliego.colocaciones
                ],
            }
            for pliego in r.pliegos
        ],
        'total': r.total,
        'por_pliego_max': r.por_pliego_max,
        'grupos': [
            {'indice': indice, 'hojas': numeros, 'etiqueta': _etiqueta_grupo(numeros)}
            for indice, numeros in enumerate(grupos)
        ],
        'vistas': vistas,
        'disenos': solicitud.info_disenos(acomodo.stickers, acomodo.ajustes, acomodo.disenos),
        'tipo': acomodo.tipo,
        'caben_por_hoja': caben,
        'caben_detalle': caben_detalle,
        'aprovechamiento': aprovechamiento,
        'sugerencia': sugerencia,
        'orientacion_sugerida': sugerencia['orientacion'] if sugerencia else None,
        'usa_sangrado': any(usa_sangrado(a) for a in acomodo.ajustes.values()),
        'avisos': [a['texto'] for a in acomodo.avisos_detalle],
        'avisos_detalle': acomodo.avisos_detalle,
        'faltantes': [falta['id'] for falta in acomodo.faltantes],
        'bloqueo': solicitud.mensaje_bloqueo(acomodo.faltantes),
    })


def _etiqueta_grupo(numeros):
    if len(numeros) == 1:
        return f'hoja {numeros[0]}'
    if all(b - a == 1 for a, b in zip(numeros, numeros[1:])):
        return f'hojas {numeros[0]}–{numeros[-1]}'
    return 'hojas ' + ', '.join(str(n) for n in numeros)


def _vistas(acomodo, grupos):
    pliegos = {pliego.numero: pliego for pliego in acomodo.resultado.pliegos}

    def url_vista(id_diseno):
        return url_for('stickers.vista_biblioteca', id_diseno=id_diseno)

    return [
        {
            'hojas': numeros,
            'svg': svg_previsualizacion(
                acomodo.hoja, acomodo.marcas, pliegos[numeros[0]],
                acomodo.disenos, acomodo.ajustes, url_vista, plantilla=acomodo.plantilla,
            ),
        }
        for numeros in grupos
    ]


@stickers_bp.route('/api/exportar/<tipo>', methods=['POST'])
@permiso_requerido('stickers.usar')
def exportar(tipo):
    if tipo not in TIPOS_EXPORTACION:
        return _error('Tipo de exportación no válido.', 404)
    acomodo, error = _preparar_acomodo()
    if error:
        return error
    if acomodo.faltantes:  # nunca se imprime un pedido incompleto
        return _error(solicitud.mensaje_bloqueo(acomodo.faltantes))
    if acomodo.tipo == 'sin_corte' and tipo != 'impresion':
        return _error('Este trabajo es solo de impresión.')
    if acomodo.resultado.total == 0:
        return _error('No hay stickers que exportar: ninguno cabe en la hoja.')
    if acomodo.plantilla is not None and not acomodo.plantilla.get('valida', False):
        return _error(acomodo.plantilla.get('error') or 'La plantilla no es válida.')

    try:
        if tipo == 'corte':
            grupos = agrupar_pliegos_identicos(acomodo.resultado)
            try:
                indice = int(request.args.get('grupo', ''))
            except ValueError:
                indice = -1
            if not 0 <= indice < len(grupos):
                return _error('El grupo de hojas no existe.')
            numeros = grupos[indice]
            pliego = acomodo.resultado.pliegos[numeros[0] - 1]
            if acomodo.plantilla is not None:
                contenido = pdf_corte_signmaster(
                    acomodo.hoja, pliego, acomodo.ajustes, acomodo.disenos, acomodo.plantilla["gris"]
                )
            else:
                contenido = generar_pdf_corte(
                    acomodo.hoja, acomodo.marcas, pliego, acomodo.ajustes, acomodo.incluir_marcas,
                    disenos=acomodo.disenos,
                )
            nombre = f'corte_{_sufijo_hojas(numeros)}.pdf'
        else:
            contenido = generar_pdf_impresion(
                acomodo.hoja, acomodo.marcas, acomodo.resultado, acomodo.disenos, acomodo.ajustes
            )
            nombre = 'impresion.pdf'
            if acomodo.plantilla is not None:
                contenido = combinar_con_plantilla(
                    contenido, acomodo.ruta_plantilla, acomodo.area,
                    acomodo.ocultar_gris, meta=acomodo.plantilla,
                    rotulo=(acomodo.nombre_trabajo, datetime.now().strftime('%d/%m/%Y')),
                )
                nombre = f'impresion_{acomodo.plantilla_slug}.pdf'
    except ValueError as exc:
        return _error(str(exc))

    _marcar_uso(acomodo)
    _registrar('STICKERS_EXPORTADO', acomodo.detalle(tipo))
    return send_file(io.BytesIO(contenido), mimetype='application/pdf', as_attachment=True, download_name=nombre)


def _marcar_uso(acomodo):
    """El contador de usos no debe impedir la descarga."""
    try:
        biblioteca.marcar_uso(_raiz(), [s.id_diseno for s in acomodo.stickers])
    except Exception:
        current_app.logger.exception('No se pudo actualizar el uso de los diseños.')


@stickers_bp.route('/api/signcut', methods=['POST'])
@permiso_requerido('stickers.usar')
def enviar_signcut():
    carpeta = current_app.config.get('CARPETA_SIGNCUT', '')
    if not carpeta:
        return _error('No hay carpeta de SignCut configurada (variable CARPETA_SIGNCUT).')
    carpeta = Path(carpeta)
    if not carpeta.is_dir():
        return _error(f'La carpeta de SignCut no existe: {carpeta}')

    acomodo, error = _preparar_acomodo()
    if error:
        return error
    if acomodo.faltantes:
        return _error(solicitud.mensaje_bloqueo(acomodo.faltantes))
    if acomodo.tipo == 'sin_corte':
        return _error('Este trabajo es solo de impresión.')
    if acomodo.resultado.total == 0:
        return _error('No hay stickers que enviar: ninguno cabe en la hoja.')

    marca = datetime.now().strftime('%Y%m%d-%H%M%S')
    escritas = []
    try:
        for nombre, datos in _archivos_corte(acomodo):
            if not nombre.endswith('.pdf'):
                continue
            ruta = carpeta / f'{marca}_{nombre}'
            with open(ruta, 'wb') as destino:
                destino.write(datos)
            escritas.append(str(ruta))
    except OSError as exc:
        current_app.logger.exception('No se pudo escribir en la carpeta de SignCut.')
        return _error(f'No se pudo escribir en la carpeta de SignCut: {exc.strerror or exc}')

    _registrar('STICKERS_EXPORTADO', acomodo.detalle('signcut'))
    return jsonify({'success': True, 'archivos': escritas})
