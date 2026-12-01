(function () {
    'use strict';

    const app = document.getElementById('stickers-app');
    if (!app) return;

    const API = app.dataset.api;
    const MAX_BYTES = Number(app.dataset.maxBytes);
    const enMb = (bytes) => `${(bytes / 1048576).toFixed(1)} MB`;
    const CLAVE = 'pf_stickers_estado';
    const PRESETS = { carta: [215.9, 279.4], tabloide: [304.8, 457.2] };
    const {
        VERSION, TIPO_INICIAL, AJUSTE_DEFECTO, ajusteInicial, alEntrar, revisarPlantilla, migrarDiseno,
        HOJAS_FISICAS, TITULOS_PLANTILLA, hojaConAviso, plegarAlAgregar, resumenHoja, medidaCm, nombrePlantilla,
    } = window.StickersMigracion;
    const AVISOS_PLANTILLA = {
        sin_plantilla: 'Este trabajo no tiene plantilla de corte. Elige una; tus diseños no cambiaron.',
        no_disponible: 'La plantilla de este trabajo ya no está disponible. Elige otra; tus diseños no cambiaron.',
    };
    const FORMAS = [
        ['rectangulo', 'Rectángulo', 'square'], ['circulo', 'Círculo', 'circle'],
        ['silueta', 'Silueta', 'bounding-box-circles'],
    ];
    // Cada modo con un dibujo pequeño: el marco es el corte y lo relleno, la imagen.
    const MARCO = '<rect x="1" y="1" width="18" height="14" rx="2" fill="none" stroke="currentColor" stroke-width="1.4"/>';
    const MODOS = [
        ['cubrir', 'Cubrir', '<ellipse cx="10" cy="8" rx="10" ry="8" fill="currentColor" opacity=".4"/>'
            + '<rect x="4" y="3" width="12" height="10" rx="1" fill="none" stroke="currentColor" stroke-width="1.4"/>'],
        ['ajustar', 'Ajustar', `${MARCO}<circle cx="10" cy="8" r="4" fill="currentColor"/>`],
        ['estirar', 'Estirar', `${MARCO}<ellipse cx="10" cy="8" rx="7.4" ry="5" fill="currentColor"/>`],
    ];
    // Lo que copia un preset: nunca cantidad, medidas ni candado.
    const CAMPOS_PRESET = [
        'forma', 'modo', 'ajuste_mm', 'sangrado_mm', 'padding_mm', 'radio_esquina_mm', 'color_fondo',
        'umbral_alfa', 'rellenar_huecos',
    ];
    const TAMANOS_MM = [50, 70, 100];
    const MARGEN_MINIMO_MM = 40; // margen inferior que exige el plotter
    const AYUDA_TAMANO = 'Ajusta el lado más largo a esta medida; el otro se calcula solo (con el candado abierto no cambia)';
    const MOTIVO_SIN_RENOMBRAR = 'Solo quien creó o guardó el trabajo, o un administrador, puede renombrarlo.';

    const $ = (sel, el = document) => el.querySelector(sel);
    const $$ = (sel, el = document) => Array.from(el.querySelectorAll(sel));

    function estadoInicial() {
        return {
            version: VERSION,
            tipo: TIPO_INICIAL,
            plantilla: null,
            hoja: { preset: 'carta', ancho_mm: 215.9, alto_mm: 279.4, margen_mm: 5, orientacion: 'vertical' },
            marcas: {
                activas: true, tipo: 'L', largo_mm: 10, grosor_mm: 0.5, distancia_borde_mm: 10,
                holgura_mm: 3, distancia_inferior_mm: 40, incluir_corte: true,
            },
            separacion_mm: 3,
            rellenar: false,
            disenos: [],
            vista: 0,
            hojaPlegada: false, // solo de la pantalla: no se guarda con el trabajo
            trabajo: null, // trabajo guardado que está abierto: {id, nombre, cliente, revision}
            cambios: false, // hay cambios sin guardar en el servidor
        };
    }

    let estado = cargarEstado();
    let plantillasLista = [];
    let plantillasCargadas = null; // null: cargando; false: no se pudieron cargar
    let resultado = null;
    let resultadoValido = false;
    let temporizador = null;
    let controlador = null;
    const bibCache = new Map();
    const seleccion = new Set();
    let bibPeticion = 0;
    let separando = false;
    let deshacer = null; // última separación, mientras no haya otro cambio
    const ladoPorGrupo = new Map();
    let generacion = 0; // cambia al abrir otro trabajo o empezar uno nuevo
    let ediciones = 0; // cambios hechos por el usuario desde que se abrió la página
    let guardandoTrabajo = false;

    // Completa y migra un estado guardado en este navegador o en el servidor.
    function normalizarEstado(g) {
        const base = estadoInicial();
        const restaurado = Object.assign(base, g, {
            hoja: Object.assign(base.hoja, g.hoja || {}),
            marcas: Object.assign(base.marcas, g.marcas || {}),
        });
        restaurado.disenos = (Array.isArray(g.disenos) ? g.disenos : [])
            .filter((d) => d && typeof d.id === 'string')
            .map((d) => migrarDiseno(d, g.version));
        restaurado.version = VERSION;
        delete restaurado.ocultar_gris; // la opción ya no existe
        if (!['con_corte', 'sin_corte'].includes(restaurado.tipo)) restaurado.tipo = 'con_corte';
        if (!['carta', 'tabloide', 'personalizada'].includes(restaurado.hoja.preset)) restaurado.hoja.preset = 'carta';
        if (!Number.isInteger(restaurado.vista)) restaurado.vista = 0;
        restaurado.hojaPlegada = restaurado.hojaPlegada === true;
        if (!(Number(restaurado.marcas.distancia_inferior_mm) >= 40)) restaurado.marcas.distancia_inferior_mm = 40;
        return restaurado;
    }

    function cargarEstado() {
        try {
            const g = JSON.parse(localStorage.getItem(CLAVE) || 'null');
            if (!g || typeof g !== 'object') return estadoInicial();
            const restaurado = normalizarEstado(g);
            // Lo que ya estaba en pantalla antes de poder guardar trabajos está sin guardar.
            if (typeof g.cambios !== 'boolean') restaurado.cambios = restaurado.disenos.length > 0;
            return alEntrar(restaurado);
        } catch (e) {
            return estadoInicial();
        }
    }

    function guardar() {
        try {
            localStorage.setItem(CLAVE, JSON.stringify(estado));
        } catch (e) { /* almacenamiento lleno o bloqueado */ }
    }

    // marcar: false para lo que no altera el trabajo guardado.
    function cambio({ marcar = true } = {}) {
        olvidarDeshacer();
        if (marcar) {
            ediciones += 1;
            estado.cambios = true;
        }
        guardar();
        renderTrabajo();
        renderPasoHoja();
        programarCalculo();
    }

    function olvidarDeshacer() {
        if (!deshacer) return;
        deshacer = null;
        $$('[data-accion="deshacer"]').forEach((b) => b.remove());
    }

    function calculoPendiente() {
        return temporizador !== null || controlador !== null;
    }

    function leerRuta(ruta) {
        return ruta.split('.').reduce((o, k) => (o == null ? undefined : o[k]), estado);
    }

    function escribirRuta(ruta, valor) {
        const claves = ruta.split('.');
        const ultima = claves.pop();
        claves.reduce((o, k) => o[k], estado)[ultima] = valor;
    }

    function disenoPorId(id) {
        return estado.disenos.find((d) => d.id === id);
    }

    function plantillaActual() {
        if (estado.tipo !== 'con_corte' || !estado.plantilla) return null;
        return plantillasLista.find((p) => p.slug === estado.plantilla) || null;
    }

    // Con corte no se calcula, exporta ni guarda hasta elegir plantilla.
    function faltaPlantilla() {
        return estado.tipo === 'con_corte' && !estado.plantilla;
    }

    function hojaDims() {
        const h = estado.hoja;
        if (h.preset === 'personalizada') return [h.ancho_mm, h.alto_mm];
        const [a, b] = PRESETS[h.preset] || PRESETS.carta;
        return h.orientacion === 'horizontal' ? [b, a] : [a, b];
    }

    function payload() {
        const [ancho, alto] = hojaDims();
        const m = estado.marcas;
        return {
            version: VERSION,
            tipo: estado.tipo,
            plantilla: estado.tipo === 'con_corte' ? (estado.plantilla || null) : null,
            // Al pie de las hojas con plantilla se imprime el nombre del trabajo.
            nombre_trabajo: estado.trabajo ? estado.trabajo.nombre : null,
            hoja: { ancho_mm: ancho, alto_mm: alto, margen_mm: estado.hoja.margen_mm },
            marcas: {
                activas: !!m.activas,
                tipo: m.tipo,
                largo_mm: m.largo_mm,
                grosor_mm: m.grosor_mm,
                distancia_borde_mm: m.distancia_borde_mm,
                holgura_mm: m.holgura_mm,
                distancia_inferior_mm: m.distancia_inferior_mm,
            },
            incluir_marcas_corte: !!m.incluir_corte,
            separacion_mm: estado.separacion_mm,
            rellenar: !!estado.rellenar,
            disenos: estado.disenos.map(datosDiseno),
        };
    }

    function datosDiseno(d) {
        return {
            id: d.id,
            ancho_mm: d.ancho_mm,
            alto_mm: d.alto_mm,
            cantidad: d.cantidad,
            forma: d.forma,
            modo: d.modo,
            sangrado_mm: d.sangrado_mm,
            padding_mm: d.padding_mm,
            radio_esquina_mm: d.radio_esquina_mm,
            ajuste_mm: d.ajuste_mm,
            color_fondo: d.color_fondo || null,
            umbral_alfa: d.umbral_alfa,
            rellenar_huecos: !!d.rellenar_huecos,
            candado: !!d.candado,
            ancla: d.ancla || null,
            temporal: !!d.temporal,
            nombre: d.nombre,
        };
    }

    function esc(texto) {
        return String(texto == null ? '' : texto).replace(/[&<>"']/g, (c) => (
            { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
        ));
    }

    function num(valor, decimales = 1) {
        return Number(valor).toLocaleString('es-MX', { maximumFractionDigits: decimales });
    }

    function redondear(valor, decimales = 1) {
        const f = 10 ** decimales;
        return Math.round(valor * f) / f;
    }

    // El estado, lo guardado y la API usan mm; la interfaz muestra y recibe cm.
    function aCm(mm, decimales = 2) {
        return mm == null || mm === '' ? '' : (Number(mm) / 10).toFixed(decimales);
    }

    function deCm(cm) {
        return redondear(cm * 10, 3);
    }

    function toast(mensaje, tipo = 'danger') {
        const iconos = { danger: 'x-circle', warning: 'exclamation-triangle', success: 'check-circle', info: 'info-circle' };
        const el = document.createElement('div');
        el.className = `toast align-items-center text-bg-${tipo} border-0`;
        el.setAttribute('role', 'alert');
        el.setAttribute('aria-live', 'assertive');
        el.setAttribute('aria-atomic', 'true');
        el.innerHTML = `<div class="d-flex"><div class="toast-body"><i class="bi bi-${iconos[tipo] || 'info-circle'} me-2"></i>${esc(mensaje)}</div>`
            + '<button type="button" class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast" aria-label="Cerrar"></button></div>';
        $('#st-toasts').appendChild(el);
        el.addEventListener('hidden.bs.toast', () => el.remove());
        bootstrap.Toast.getOrCreateInstance(el, { delay: tipo === 'danger' ? 6000 : 4500 }).show();
    }

    async function errorDe(respuesta) {
        let mensaje = respuesta.status === 413 ? 'El archivo supera el límite de subida' : `Error ${respuesta.status}`;
        let datos = null;
        try {
            datos = await respuesta.json();
            if (datos && datos.error) mensaje = datos.error;
        } catch (e) { /* respuesta sin JSON */ }
        const error = new Error(mensaje);
        error.datos = datos;
        return error;
    }

    async function api(ruta, opciones = {}) {
        const op = Object.assign({}, opciones);
        op.headers = Object.assign({ 'X-Requested-With': 'XMLHttpRequest' }, opciones.headers || {});
        if ('json' in op) {
            op.body = JSON.stringify(op.json);
            op.headers['Content-Type'] = 'application/json';
            delete op.json;
        }
        const respuesta = await fetch(API + ruta, op);
        if (!respuesta.ok) throw await errorDe(respuesta);
        // Esta API responde JSON o archivos; un HTML es otra cosa (p. ej. la página de login) y no debe
        // descargarse como si fuera el archivo exportado.
        if ((respuesta.headers.get('Content-Type') || '').includes('text/html')) {
            throw new Error('Respuesta inesperada del servidor. Recarga la página.');
        }
        return respuesta;
    }

    async function apiJson(ruta, opciones) {
        const respuesta = await api(ruta, opciones);
        let datos;
        try {
            datos = await respuesta.json();
        } catch (e) {
            throw new Error('Respuesta inesperada del servidor.');
        }
        if (datos && datos.success === false) throw new Error(datos.error || 'Ocurrió un error.');
        return datos;
    }

    function nombreDeDisposicion(cabecera) {
        if (!cabecera) return null;
        const utf = /filename\*\s*=\s*UTF-8''([^;]+)/i.exec(cabecera);
        if (utf) {
            try { return decodeURIComponent(utf[1].trim().replace(/^"|"$/g, '')); } catch (e) { /* sigue */ }
        }
        const simple = /filename\s*=\s*"?([^";]+)"?/i.exec(cabecera);
        return simple ? simple[1].trim() : null;
    }

    const previewBox = $('#preview-box');
    const previewSvg = $('#preview-svg');

    function setCargando(activo) {
        previewBox.classList.toggle('cargando', activo);
    }

    function programarCalculo() {
        clearTimeout(temporizador);
        temporizador = null;
        if (!estado.disenos.length || faltaPlantilla()) {
            if (controlador) controlador.abort();
            controlador = null;
            resultado = null;
            resultadoValido = false;
            setCargando(false);
            renderResultado();
            return;
        }
        setCargando(true);
        temporizador = setTimeout(calcular, 350);
        $$('[data-accion="separar"]').forEach((b) => { b.disabled = true; });
    }

    async function calcular() {
        temporizador = null;
        if (controlador) controlador.abort();
        const c = new AbortController();
        controlador = c;
        try {
            const enviado = payload();
            const datos = await apiJson('calcular', { method: 'POST', json: enviado, signal: c.signal });
            if (c !== controlador) return;
            resultado = datos;
            resultadoValido = true;
            aplicarFaltantes(enviado.disenos);
            aplicarMedidas(enviado.disenos);
            if (estado.vista >= (datos.vistas || []).length || estado.vista < 0) {
                estado.vista = 0;
                guardar();
            }
            renderResultado();
        } catch (e) {
            if (e.name === 'AbortError' || c !== controlador) return;
            resultadoValido = false;
            renderBotones();
            toast(e.message);
        } finally {
            if (c === controlador) {
                controlador = null;
                setCargando(false);
                renderInfoDisenos();
            }
        }
    }

    // El servidor indica qué imágenes del trabajo ya no existen.
    function aplicarFaltantes(enviados) {
        const faltan = new Set(resultado.faltantes || []);
        let cambiaron = false;
        enviados.forEach((enviado) => {
            const d = disenoPorId(enviado.id);
            if (d && !!d.faltante !== faltan.has(d.id)) {
                d.faltante = faltan.has(d.id);
                cambiaron = true;
            }
        });
        if (cambiaron) {
            guardar();
            renderDisenos();
        }
    }

    // En silueta con candado el servidor calcula la otra medida para no deformar el dibujo.
    function aplicarMedidas(enviados) {
        let cambiaron = false;
        enviados.forEach((enviado) => {
            const d = disenoPorId(enviado.id);
            const medidas = resultado.disenos && resultado.disenos[enviado.id];
            // Si el diseño cambió mientras se calculaba, vale el siguiente cálculo.
            if (!d || !medidas || !medidas.ancla || JSON.stringify(datosDiseno(d)) !== JSON.stringify(enviado)) return;
            Object.assign(d, { ancho_mm: medidas.ancho_mm, alto_mm: medidas.alto_mm, ancla: medidas.ancla });
            d.proporcion = d.alto_mm / d.ancho_mm;
            cambiaron = true;
            const fila = $$('.diseno-fila', lista).find((f) => f.dataset.id === d.id);
            if (fila) escribirMedidas(fila, d);
        });
        if (cambiaron) guardar();
    }

    // No toca el campo donde se está escribiendo.
    function escribirMedidas(fila, d) {
        ['ancho_mm', 'alto_mm'].forEach((campo) => {
            const el = $(`[data-campo="${campo}"]`, fila);
            if (el !== document.activeElement) el.value = aCm(d[campo], 1);
        });
    }

    function ayudaAjuste(mm) {
        if (mm > 0) return `Corta ${aCm(mm)} cm afuera (borde blanco)`;
        if (mm < 0) return `Corta ${aCm(-mm)} cm adentro (sin borde blanco)`;
        return 'Corta al ras';
    }

    function renderControles() {
        $$('input[name="tipo"]').forEach((r) => { r.checked = r.value === estado.tipo; });
        $$('input[name="preset"]').forEach((r) => { r.checked = r.value === estado.hoja.preset; });
        $$('[data-estado]').forEach((el) => {
            const valor = leerRuta(el.dataset.estado);
            if (el.type === 'checkbox') el.checked = !!valor;
            else if (el.dataset.cm) el.value = aCm(valor, Number(el.dataset.cm));
            else el.value = valor == null ? '' : valor;
        });
        renderOrientacion();
    }

    function renderOrientacion() {
        $$('#orientacion [data-orientacion]').forEach((b) => {
            b.classList.toggle('activo', b.dataset.orientacion === estado.hoja.orientacion);
        });
    }

    // La hoja en pequeño: área donde se acomoda y marcas de registro.
    function dibujoHoja(hojaFisica, p) {
        const [ancho, alto] = hojaFisica === 'personalizada'
            ? [p.hoja_ancho_mm, p.hoja_alto_mm] : PRESETS[hojaFisica];
        let contenido = '';
        if (p && p.area && p.marcas_bbox) {
            const dx = p.dx || 0;
            const dy = p.dy || 0;
            const [x0, y0, x1, y1] = p.area;
            const [a, b, c, d] = p.marcas_bbox.map((v, i) => v + (i % 2 ? dy : dx));
            const L = 22;
            contenido = `<rect class="area" x="${x0 + dx}" y="${y0 + dy}" width="${x1 - x0}" height="${y1 - y0}"/>`
                + `<path class="marcas" d="M${a + L} ${b}H${a}V${b + L}M${c - L} ${b}H${c}V${b + L}`
                + `M${a + L} ${d}H${a}V${d - L}M${c - L} ${d}H${c}V${d - L}"/>`;
        }
        return `<svg viewBox="-3 -3 ${ancho + 6} ${alto + 6}" aria-hidden="true"><rect class="hoja" width="${ancho}" height="${alto}"/>${contenido}</svg>`;
    }

    function filaPlantillaHtml(hojaFisica, p) {
        const personalizada = hojaFisica === 'personalizada';
        const { titulo, detalle } = p ? nombrePlantilla(p)
            : { titulo: TITULOS_PLANTILLA[hojaFisica], detalle: 'Sin plantilla' };
        const elegida = !!p && p.valida && estado.plantilla === p.slug;
        const disponible = !!p && p.valida;
        let motivo = 'Aún no hay plantilla; súbela en el engrane';
        if (p && !p.valida) {
            motivo = 'Esta plantilla necesita regenerarse';
            if (p.libre_abajo != null && p.libre_abajo < MARGEN_MINIMO_MM) {
                motivo += `. Margen inferior ⚠ ${aCm(p.libre_abajo)} cm`;
            }
        }
        // Sigue recibiendo el puntero y el foco para poder mostrar su motivo.
        const atributos = (p ? ` data-slug="${esc(p.slug)}"` : '')
            + (disponible ? ` aria-pressed="${elegida}" title="${esc(p.nombre)}"`
                : ` aria-disabled="true" data-bs-title="${esc(motivo)}"`);
        const clases = `fila-plantilla${personalizada ? ' personalizada' : ''}${elegida ? ' activo' : ''}`
            + `${disponible ? '' : ' no-disponible'}`;
        return `<button type="button" class="${clases}"${atributos}>`
            + `${dibujoHoja(hojaFisica, p)}<span class="titulo">${esc(titulo)}</span>`
            + `<span class="nombre-plantilla text-truncate">${esc(detalle)}</span>`
            + `${p && !p.valida ? '<i class="bi bi-exclamation-triangle"></i>' : ''}</button>`;
    }

    function renderTarjetasPlantilla() {
        const contenedor = $('#tarjetas-plantilla');
        quitarAyudas(contenedor);
        if (!plantillasCargadas && !plantillasLista.length) {
            contenedor.innerHTML = `<div class="nota-paso">${plantillasCargadas === null ? 'Cargando plantillas…' : 'No se pudieron cargar las plantillas. Recarga la página.'}</div>`;
            return;
        }
        // Una fila por plantilla y, si de un tamaño fijo no hay ninguna, una que lo dice.
        // Las personalizadas van después.
        const fijas = Object.keys(TITULOS_PLANTILLA).map((hoja) => {
            const suyas = plantillasLista.filter((p) => p.hoja_fisica === hoja);
            return (suyas.length ? suyas : [null]).map((p) => filaPlantillaHtml(hoja, p)).join('');
        });
        const libres = plantillasLista.filter((p) => p.hoja_fisica === 'personalizada')
            .map((p) => filaPlantillaHtml('personalizada', p));
        contenedor.innerHTML = [...fijas, ...libres].join('');
    }

    function nombreHojaFisica(p) {
        if (p.hoja_fisica === 'personalizada') return medidaCm(p.hoja_ancho_mm, p.hoja_alto_mm);
        return HOJAS_FISICAS[p.hoja_fisica] || p.hoja_fisica || '—';
    }

    function avisoDeHoja() {
        return hojaConAviso(estado, plantillasCargadas === false && !plantillasLista.length);
    }

    function renderPasoHoja() {
        const conAviso = avisoDeHoja();
        // Con un aviso pendiente el paso se abre, y al resolverlo no se vuelve a plegar solo.
        if (conAviso && estado.hojaPlegada) {
            estado.hojaPlegada = false;
            guardar();
        }
        const plegada = estado.hojaPlegada;
        $('#cuerpo-hoja').classList.toggle('d-none', plegada);
        const boton = $('#btn-plegar-hoja');
        boton.disabled = conAviso;
        boton.setAttribute('aria-expanded', !plegada);
        const resumen = plegada ? resumenHoja(estado, plantillasLista) : '';
        $('#resumen-hoja').textContent = resumen ? ` · ${resumen}` : '';
        boton.title = conAviso ? '' : (plegada ? 'Abrir el paso Hoja' : 'Plegar');
        $('#icono-plegar').className = `bi bi-${plegada ? 'pencil' : 'chevron-up'}${conAviso ? ' d-none' : ''}`;
    }

    function renderModo() {
        const conCorte = estado.tipo === 'con_corte';
        const p = plantillaActual();
        $('#grupo-plantilla').classList.toggle('d-none', !conCorte);
        $('#info-plantilla').classList.toggle('d-none', !p);
        $('#aviso-plantilla').classList.toggle('d-none', !faltaPlantilla());
        // Con corte, tamaño, orientación y margen los da la plantilla.
        $('#grupo-tamano').classList.toggle('d-none', conCorte);
        $('#grupo-margen').classList.toggle('d-none', conCorte);
        $('#linea-ajustes-hoja').classList.toggle('d-none', faltaPlantilla());
        $('#hoja-personalizada').classList.toggle('d-none', estado.hoja.preset !== 'personalizada');
        renderTarjetasPlantilla();
        if (p) {
            const [x0, y0, x1, y1] = p.area || [0, 0, 0, 0];
            $('#chip-hoja-fisica').textContent = nombreHojaFisica(p);
            $('#chip-area').textContent = `${aCm(x1 - x0, 1)} × ${aCm(y1 - y0, 1)} cm`;
            $('#chip-margen').textContent = p.libre_abajo != null
                ? `${p.libre_abajo >= MARGEN_MINIMO_MM ? '✓' : '⚠'} ${aCm(p.libre_abajo)} cm` : '—';
        }
        $$('.solo-corte').forEach((el) => el.classList.toggle('d-none', !conCorte));
        if (!conCorte) popsAyuda.forEach((pop) => pop.hide());
        renderPasoHoja();
        renderBotones();
    }

    function aplicarOrientacion(orientacion) {
        const h = estado.hoja;
        if (h.preset === 'personalizada') {
            const horizontal = h.ancho_mm > h.alto_mm;
            if ((orientacion === 'horizontal') !== horizontal && h.ancho_mm !== h.alto_mm) {
                [h.ancho_mm, h.alto_mm] = [h.alto_mm, h.ancho_mm];
                $('#hoja-ancho').value = aCm(h.ancho_mm, 1);
                $('#hoja-alto').value = aCm(h.alto_mm, 1);
            }
        }
        h.orientacion = orientacion;
        renderOrientacion();
        renderSugerida();
        cambio();
    }

    const lista = $('#lista-disenos');
    const inputReemplazo = $('#reemplazo-archivo');
    let tarjetaAReemplazar = null;

    function ayudaI(texto) {
        return `<span class="ayuda-i" tabindex="0" role="button" aria-label="${esc(texto)}" data-bs-title="${esc(texto)}"><i class="bi bi-info-circle"></i></span>`;
    }

    function campoCm(d, campo, minimo, maximo, paso, clase = '') {
        return `<input type="number" class="form-control ${clase}" data-campo="${campo}" min="${minimo}" max="${maximo}" step="${paso}" value="${aCm(d[campo])}">`;
    }

    function filaAjuste(columna, etiqueta, control) {
        return `<div class="campo-linea" data-col="${columna}"><div class="st-label">${etiqueta}</div>${control}</div>`;
    }

    function filaHtml(d) {
        const formas = FORMAS.map(([v, texto, icono]) => {
            // Sigue siendo pulsable para poder explicar por qué no está disponible.
            const sin = v === 'silueta' && !d.tiene_alfa
                ? ' class="no-disponible" aria-disabled="true" title="La silueta necesita una imagen PNG con transparencia"' : '';
            return `<button type="button" data-accion="forma" data-valor="${v}"${sin}><i class="bi bi-${icono}"></i>${texto}</button>`;
        }).join('');
        const modos = MODOS.map(([v, texto, dibujo]) => (
            `<button type="button" data-accion="modo" data-valor="${v}"><svg viewBox="0 0 20 16" width="20" height="16" aria-hidden="true">${dibujo}</svg>${texto}</button>`
        )).join('');
        const tamanos = TAMANOS_MM.map((mm) => `<button type="button" class="btn-mini" data-accion="medida" data-mm="${mm}">${mm / 10} cm</button>`).join('');
        const conColor = !!d.color_fondo;
        return `
        <div class="diseno-fila${d.faltante ? ' faltante' : ''}" data-id="${esc(d.id)}">
            <div class="d-flex align-items-center gap-2">
                ${d.faltante ? '<div class="mini mini-falta"><i class="bi bi-image"></i></div>' : `<img class="mini" src="${esc(d.url_mini)}" alt="" loading="lazy">`}
                <div class="nombre text-truncate flex-grow-1 min-w-0" title="${esc(d.nombre)}">${esc(d.nombre)}</div>
                <button type="button" class="btn-icono btn-chico${d.abierto ? ' activo' : ''}" data-accion="ajustes" aria-expanded="${!!d.abierto}" title="Más ajustes" aria-label="Más ajustes"><i class="bi bi-sliders"></i></button>
                <button type="button" class="btn-icono btn-chico" data-accion="quitar" title="Quitar del trabajo" aria-label="Quitar del trabajo"><i class="bi bi-x-lg"></i></button>
            </div>
            <div class="fila-medidas">
                <label><span class="st-label">Cantidad</span><input type="number" class="form-control" data-campo="cantidad" min="1" max="5000" step="1" value="${esc(d.cantidad)}"></label>
                <label><span class="st-label">Ancho (cm)</span><input type="number" class="form-control" data-campo="ancho_mm" min="0.5" max="100" step="0.1" value="${aCm(d.ancho_mm, 1)}"></label>
                <button type="button" class="btn-icono btn-chico${d.candado ? ' activo' : ''}" data-accion="candado" aria-pressed="${!!d.candado}" title="Mantener proporción" aria-label="Mantener proporción"><i class="bi bi-${d.candado ? 'lock-fill' : 'unlock'}"></i></button>
                <label><span class="st-label">Alto (cm)</span><input type="number" class="form-control" data-campo="alto_mm" min="0.5" max="100" step="0.1" value="${aCm(d.alto_mm, 1)}"></label>
            </div>
            <div class="tamanos-rapidos"><span class="text-muted">Tamaño rápido${ayudaI(AYUDA_TAMANO)}</span>${tamanos}</div>
            <div class="segmentado formas" role="group" aria-label="Forma de corte">${formas}</div>
            <div class="fila-ajuste">
                <label class="d-flex align-items-center gap-2 mb-0"><span class="st-label mb-0">Ajuste de corte (cm)</span>${campoCm(d, 'ajuste_mm', -0.5, 1, 0.05, 'inp-ajuste')}</label>
                <div class="ayuda-ajuste"></div>
            </div>
            <div class="info-dibujo d-none"></div>
            <div class="info-dibujo nota-candado d-none">Con el candado cerrado, Estirar actúa como Cubrir. Ábrelo para estirar.</div>
            ${d.faltante ? avisoFaltanteHtml(d) : ''}
            <div class="acciones-diseno">
                ${d.temporal && !d.faltante ? '<span class="etiqueta-temporal">Temporal</span><button type="button" class="btn-mini" data-accion="guardar-biblioteca"><i class="bi bi-bookmark-plus me-1"></i>Guardar en biblioteca</button>' : ''}
                <button type="button" class="btn-mini d-none" data-accion="separar"></button>
            </div>
            <ul class="avisos-diseno list-unstyled d-none"></ul>
            <div class="mas-ajustes${d.abierto ? '' : ' d-none'}">
                <div class="d-flex flex-wrap align-items-center gap-2">
                    <div class="dropdown">
                        <button type="button" class="btn-mini dropdown-toggle" data-bs-toggle="dropdown" aria-expanded="false"><i class="bi bi-stars me-1"></i>Preset</button>
                        <ul class="dropdown-menu menu-presets"></ul>
                    </div>
                    <button type="button" class="btn-mini" data-accion="aplicar-todos" title="Copia la forma y los ajustes de esta tarjeta">Aplicar a todos los diseños</button>
                </div>
                <div class="mt-2" data-col="modo">
                    <div class="st-label">Cómo se acomoda la imagen ${ayudaI('Cubrir: llena el corte y recorta lo que sobra. Ajustar: la imagen completa queda dentro. Estirar: la deforma hasta llenar el corte.')}</div>
                    <div class="segmentado modos" role="group" aria-label="Cómo se acomoda la imagen">${modos}</div>
                </div>
                <div class="campos-extra">
                    ${filaAjuste('radio', `Radio de esquina (cm) ${ayudaI('0 = recto')}`, campoCm(d, 'radio_esquina_mm', 0, 50, 0.05, 'inp-extra'))}
                    ${filaAjuste('padding', `Espacio interior (cm) ${ayudaI('Separación entre el dibujo y la orilla del corte')}`, campoCm(d, 'padding_mm', 0, 2, 0.05, 'inp-extra'))}
                    ${filaAjuste('color', 'Color de fondo', `<div class="d-flex align-items-center gap-2">
                        <input class="form-check-input mt-0" type="checkbox" data-campo="color_activo"${conColor ? ' checked' : ''} title="Usar color de fondo" aria-label="Usar color de fondo">
                        <input type="color" class="form-control form-control-color" data-campo="color_fondo" value="${esc(d.color_fondo || '#FFFFFF')}"${conColor ? '' : ' disabled'}>
                    </div>`)}
                    ${filaAjuste('sangrado', `Sangrado (cm) ${ayudaI('Imprime un poco más allá del corte para que no quede filo blanco')}`, campoCm(d, 'sangrado_mm', 0, 0.5, 0.01, 'inp-extra'))}
                    ${filaAjuste('umbral', `Umbral de silueta ${ayudaI('Qué tan transparente debe ser un píxel para quedar fuera del contorno')}`, `<input type="number" class="form-control inp-extra" data-campo="umbral_alfa" min="1" max="254" step="1" value="${esc(d.umbral_alfa)}">`)}
                    <label class="campo-linea" data-col="huecos">
                        <span class="st-label">Rellenar huecos</span>
                        <input class="form-check-input mt-0" type="checkbox" data-campo="rellenar_huecos"${d.rellenar_huecos ? ' checked' : ''}>
                    </label>
                </div>
            </div>
        </div>`;
    }

    function avisoFaltanteHtml(d) {
        const motivo = d.temporal
            ? 'Esta imagen temporal ya no existe; vuelve a agregarla'
            : 'Este diseño ya no está en la biblioteca; vuelve a agregarlo';
        return `
        <div class="aviso-faltante">
            <div><i class="bi bi-exclamation-triangle me-1"></i>${motivo}</div>
            <div class="d-flex flex-wrap gap-2 mt-1">
                <button type="button" class="btn-mini" data-accion="reemplazar"><i class="bi bi-arrow-repeat me-1"></i>Reemplazar imagen</button>
                <button type="button" class="btn-mini" data-accion="quitar"><i class="bi bi-trash me-1"></i>Quitar</button>
            </div>
            <div class="pista-soltar"><span class="en-reposo">o suelta el archivo sobre esta tarjeta</span><span class="al-soltar">Suelta aquí para reemplazar la imagen</span></div>
        </div>`;
    }

    // Agrega una tarjeta sin redibujar las demás (conserva los paneles abiertos).
    function mostrarNuevaTarjeta(d) {
        if (estado.disenos.length === 1) {
            renderDisenos();
            return;
        }
        lista.insertAdjacentHTML('beforeend', filaHtml(d));
        actualizarFila(lista.lastElementChild, d);
        renderInfoDisenos();
    }

    // Cierra las explicaciones abiertas antes de redibujar lo que las contiene.
    function quitarAyudas(contenedor) {
        $$('[data-bs-title]', contenedor).forEach((el) => {
            const ayuda = bootstrap.Tooltip.getInstance(el);
            if (ayuda) ayuda.dispose();
        });
    }

    function redibujarTarjeta(d) {
        const fila = $$('.diseno-fila', lista).find((f) => f.dataset.id === d.id);
        if (!fila) return;
        quitarAyudas(fila);
        const molde = document.createElement('template');
        molde.innerHTML = filaHtml(d).trim();
        const nueva = molde.content.firstElementChild;
        fila.replaceWith(nueva);
        actualizarFila(nueva, d);
        renderInfoDisenos();
    }

    function renderDisenos() {
        quitarAyudas(lista);
        if (!estado.disenos.length) {
            lista.innerHTML = '<div class="lista-vacia">Aún no hay diseños</div>';
            return;
        }
        const grupos = new Set();
        lista.innerHTML = estado.disenos.map((d) => {
            let barra = '';
            if (d.grupo && !grupos.has(d.grupo)) {
                grupos.add(d.grupo);
                barra = barraGrupoHtml(d.grupo);
            }
            return barra + filaHtml(d);
        }).join('');
        $$('.diseno-fila', lista).forEach((fila) => actualizarFila(fila, disenoPorId(fila.dataset.id)));
        renderInfoDisenos();
    }

    function barraGrupoHtml(grupo) {
        const figuras = estado.disenos.filter((d) => d.grupo === grupo);
        const nombre = figuras[0].grupo_nombre;
        const boton = deshacer && deshacer.grupo === grupo
            ? '<button type="button" class="btn-mini" data-accion="deshacer"><i class="bi bi-arrow-counterclockwise me-1"></i>Deshacer</button>' : '';
        return `
        <div class="grupo-figuras" data-grupo="${esc(grupo)}">
            <div class="titulo text-truncate" title="${esc(nombre)}">Figuras de ${esc(nombre)} (${figuras.length})</div>
            <div class="d-flex align-items-center gap-2 flex-wrap mt-1">
                <span class="text-muted">Lado mayor</span>
                <input type="number" class="form-control inp-mm" data-lado min="0.2" max="100" step="0.1" value="${esc(ladoPorGrupo.get(grupo) || '5.0')}" aria-label="Lado mayor en cm">
                <span class="text-muted">cm</span>
                <button type="button" class="btn-mini" data-accion="igualar">Igualar tamaño</button>
                ${boton}
            </div>
        </div>`;
    }

    // Tamaño del dibujo, avisos y botón de separar, según el último cálculo.
    function renderInfoDisenos() {
        const porDiseno = (resultado && resultado.disenos) || {};
        $$('.diseno-fila', lista).forEach((fila) => {
            const d = disenoPorId(fila.dataset.id);
            const datos = d && !d.faltante ? porDiseno[d.id] : null;
            const dibujo = $('.info-dibujo', fila);
            dibujo.classList.toggle('d-none', !datos);
            dibujo.textContent = datos
                ? `dibujo: ${aCm(datos.dibujo_mm[0], 1)} × ${aCm(datos.dibujo_mm[1], 1)} cm` : '';
            const avisos = d && !d.faltante && resultado ? (resultado.avisos_detalle || [])
                .filter((a) => a.tarjeta && a.ids.includes(d.id)).map((a) => a.tarjeta) : [];
            const caja = $('.avisos-diseno', fila);
            caja.classList.toggle('d-none', !avisos.length);
            caja.innerHTML = avisos.map((a) => `<li><i class="bi bi-exclamation-triangle me-1"></i>${esc(a)}</li>`).join('');
            const separarBoton = $('[data-accion="separar"]', fila);
            const tarjetas = d && d.forma === 'silueta' && datos ? datos.tarjetas || 0 : 0;
            separarBoton.classList.toggle('d-none', tarjetas < 2);
            separarBoton.disabled = separando || calculoPendiente() || !resultadoValido;
            if (!separando) separarBoton.innerHTML = `<i class="bi bi-scissors me-1"></i>Separar figuras (${tarjetas})`;
            $('[data-accion="aplicar-todos"]', fila).disabled = estado.disenos.length < 2;
        });
    }

    // Muestra solo los campos que aplican a la forma y marca las opciones elegidas.
    function actualizarFila(fila, d) {
        const silueta = d.forma === 'silueta';
        const adentro = d.ajuste_mm < 0; // el propio dibujo sale del corte y sirve de sangrado
        const visibles = {
            modo: !silueta,
            radio: d.forma === 'rectangulo',
            padding: !silueta && d.modo === 'ajustar' && !adentro,
            color: true,
            sangrado: !!d.color_fondo && !adentro, // sin color de fondo no tiene efecto
            umbral: silueta,
            huecos: silueta,
        };
        $$('[data-col]', fila).forEach((col) => col.classList.toggle('d-none', !visibles[col.dataset.col]));
        ['forma', 'modo'].forEach((campo) => {
            $$(`[data-accion="${campo}"]`, fila).forEach((boton) => {
                const elegido = boton.dataset.valor === d[campo];
                boton.classList.toggle('activo', elegido);
                boton.setAttribute('aria-pressed', elegido);
            });
        });
        $('.ayuda-ajuste', fila).textContent = ayudaAjuste(d.ajuste_mm);
        $('.nota-candado', fila).classList.toggle('d-none', !(!silueta && d.candado && d.modo === 'estirar'));
        $$('[data-campo="ancho_mm"], [data-campo="alto_mm"]', fila).forEach((el) => {
            el.min = silueta ? '0.1' : '0.5';
        });
    }

    // El círculo siempre mide lo mismo de ancho que de alto.
    function exigirForma(d) {
        if (d.forma !== 'circulo') return;
        d.alto_mm = d.ancho_mm;
        d.proporcion = 1;
    }

    function cambiarForma(d, forma) {
        // Si el ajuste no se ha tocado, toma el inicial de la nueva forma.
        if (d.ajuste_mm === ajusteInicial(d.forma)) d.ajuste_mm = ajusteInicial(forma);
        d.forma = forma;
        exigirForma(d);
    }

    // Ajusta el lado mayor del corte final. Devuelve false si el otro lado quedaría demasiado chico.
    function ponerLadoMayor(d, lado) {
        const vertical = d.alto_mm > d.ancho_mm;
        const mayor = vertical ? 'alto_mm' : 'ancho_mm';
        const menor = vertical ? 'ancho_mm' : 'alto_mm';
        const silueta = d.forma === 'silueta';
        let otro = d[menor];
        if (d.forma === 'circulo' || d.ancho_mm === d.alto_mm) otro = lado;
        // La silueta nunca se deforma; en las demás manda el candado.
        else if (silueta || d.candado) otro = redondear(d[menor] * lado / d[mayor], 3);
        const minimo = silueta ? 1 : 5;
        if (otro < minimo && !(silueta && d.candado)) {
            toast(`Con ${lado / 10} cm el otro lado quedaría de ${aCm(otro)} cm; el mínimo es ${aCm(minimo)} cm.`, 'warning');
            return false;
        }
        d[mayor] = lado;
        d[menor] = otro;
        d.ancla = vertical ? 'alto' : 'ancho';
        d.proporcion = d.alto_mm / d.ancho_mm;
        return true;
    }

    function actualizarCampo(d, campo, el, fila) {
        const numero = parseFloat(el.value);
        const valido = Number.isFinite(numero);
        switch (campo) {
            case 'cantidad': {
                const entero = parseInt(el.value, 10);
                if (!Number.isInteger(entero) || entero < 1) return false;
                d.cantidad = entero;
                return true;
            }
            case 'ancho_mm':
            case 'alto_mm': {
                if (!valido || numero <= 0) return false;
                const mm = deCm(numero);
                const otro = campo === 'ancho_mm' ? 'alto_mm' : 'ancho_mm';
                d.ancla = campo === 'ancho_mm' ? 'ancho' : 'alto';
                if (d.forma === 'circulo') {
                    d[otro] = mm;
                } else if (d.candado) {
                    // En silueta es provisional: el cálculo la corrige con la proporción del dibujo.
                    if (!d.proporcion) d.proporcion = d.alto_mm / d.ancho_mm;
                    const nuevo = campo === 'ancho_mm' ? mm * d.proporcion : mm / d.proporcion;
                    d[otro] = redondear(nuevo, 1);
                }
                d[campo] = mm;
                if (d.forma === 'circulo') d.proporcion = 1;
                escribirMedidas(fila, d);
                return true;
            }
            case 'ajuste_mm': {
                const mm = deCm(numero);
                if (!(mm >= -5 && mm <= 10)) return false;
                d.ajuste_mm = mm;
                actualizarFila(fila, d);
                return true;
            }
            case 'umbral_alfa':
                if (!Number.isInteger(numero) || numero < 1 || numero > 254) return false;
                d.umbral_alfa = numero;
                return true;
            case 'rellenar_huecos':
                d.rellenar_huecos = el.checked;
                return true;
            case 'color_activo': {
                const color = $('[data-campo="color_fondo"]', fila);
                color.disabled = !el.checked;
                d.color_fondo = el.checked ? color.value.toUpperCase() : null;
                actualizarFila(fila, d);
                return true;
            }
            case 'color_fondo':
                if (!$('[data-campo="color_activo"]', fila).checked) return false;
                d.color_fondo = el.value.toUpperCase();
                return true;
            default:
                if (!valido) return false;
                d[campo] = campo.endsWith('_mm') ? deCm(numero) : numero;
                return true;
        }
    }

    lista.addEventListener('input', (e) => {
        const el = e.target;
        if (el.hasAttribute('data-lado')) {
            ladoPorGrupo.set(el.closest('.grupo-figuras').dataset.grupo, el.value);
            return;
        }
        const campo = el.dataset.campo;
        if (!campo) return;
        const fila = el.closest('.diseno-fila');
        const d = fila && disenoPorId(fila.dataset.id);
        if (d && actualizarCampo(d, campo, el, fila)) cambio();
    });

    lista.addEventListener('click', (e) => {
        const boton = e.target.closest('[data-accion]');
        if (!boton) return;
        if (boton.dataset.accion === 'igualar') {
            igualarTamano(boton.closest('.grupo-figuras'));
            return;
        }
        if (boton.dataset.accion === 'deshacer') {
            deshacerSeparacion();
            return;
        }
        const fila = boton.closest('.diseno-fila');
        const d = fila && disenoPorId(fila.dataset.id);
        if (!d) return;
        if (boton.dataset.accion === 'ajustes') {
            d.abierto = !d.abierto;
            $('.mas-ajustes', fila).classList.toggle('d-none', !d.abierto);
            boton.classList.toggle('activo', d.abierto);
            boton.setAttribute('aria-expanded', d.abierto);
            guardar(); // se recuerda, pero no es un cambio del trabajo
        } else if (boton.dataset.accion === 'forma') {
            const forma = boton.dataset.valor;
            if (forma === 'silueta' && !d.tiene_alfa) {
                toast(`La silueta necesita una imagen PNG con transparencia; «${d.nombre}» no la tiene.`, 'warning');
                return;
            }
            if (forma === d.forma) return;
            cambiarForma(d, forma);
            $('[data-campo="ajuste_mm"]', fila).value = aCm(d.ajuste_mm);
            escribirMedidas(fila, d);
            actualizarFila(fila, d);
            cambio();
        } else if (boton.dataset.accion === 'modo') {
            if (boton.dataset.valor === d.modo) return;
            d.modo = boton.dataset.valor;
            actualizarFila(fila, d);
            cambio();
        } else if (boton.dataset.accion === 'medida') {
            if (!ponerLadoMayor(d, Number(boton.dataset.mm))) return;
            escribirMedidas(fila, d);
            cambio();
        } else if (boton.dataset.accion === 'preset') {
            aplicarPreset(d, boton.dataset.preset);
        } else if (boton.dataset.accion === 'preset-guardar') {
            guardarPreset(d);
        } else if (boton.dataset.accion === 'preset-eliminar') {
            eliminarPreset(boton.dataset.preset);
        } else if (boton.dataset.accion === 'aplicar-todos') {
            aplicarATodos(d);
        } else if (boton.dataset.accion === 'candado') {
            d.candado = !d.candado;
            if (d.candado) d.proporcion = d.alto_mm / d.ancho_mm;
            boton.classList.toggle('activo', d.candado);
            boton.setAttribute('aria-pressed', d.candado);
            boton.innerHTML = `<i class="bi bi-${d.candado ? 'lock-fill' : 'unlock'}"></i>`;
            actualizarFila(fila, d);
            cambio();
        } else if (boton.dataset.accion === 'quitar') {
            estado.disenos = estado.disenos.filter((x) => x.id !== d.id);
            renderDisenos();
            cambio();
        } else if (boton.dataset.accion === 'separar') {
            separar(d, boton);
        } else if (boton.dataset.accion === 'guardar-biblioteca') {
            guardarEnBiblioteca(d, boton);
        } else if (boton.dataset.accion === 'reemplazar') {
            tarjetaAReemplazar = d.id;
            inputReemplazo.click();
        }
    });

    // --- Presets ------------------------------------------------------------

    let presets = null; // se piden al abrir la lista

    function ajustesDe(d) {
        return Object.fromEntries(CAMPOS_PRESET.map((c) => [c, d[c] === undefined ? null : d[c]]));
    }

    // Devuelve false si la tarjeta no admite esos ajustes (silueta sin transparencia).
    function aplicarAjustes(d, ajustes) {
        if (ajustes.forma === 'silueta' && !d.tiene_alfa) return false;
        CAMPOS_PRESET.forEach((c) => { if (c in ajustes) d[c] = ajustes[c]; });
        exigirForma(d);
        return true;
    }

    async function cargarPresets() {
        presets = (await apiJson('presets')).presets || [];
    }

    function menuPresetsHtml() {
        if (!presets) return '<li><span class="dropdown-item-text text-muted">Cargando…</span></li>';
        const filas = presets.map((p) => `
            <li class="fila-preset">
                <button type="button" class="dropdown-item text-truncate" data-accion="preset" data-preset="${esc(p.id)}" title="${esc(p.nombre)}">${esc(p.nombre)}</button>
                ${p.puede_eliminar ? `<button type="button" class="btn-icono btn-chico borrar-preset" data-accion="preset-eliminar" data-preset="${esc(p.id)}" title="Eliminar preset" aria-label="Eliminar preset ${esc(p.nombre)}"><i class="bi bi-trash"></i></button>` : ''}
            </li>`).join('');
        return `${filas}<li><hr class="dropdown-divider"></li>
            <li><button type="button" class="dropdown-item" data-accion="preset-guardar"><i class="bi bi-plus-lg me-1"></i>Guardar ajustes actuales como preset</button></li>`;
    }

    // La lista se pide cada vez que se abre: otros equipos pueden haber guardado presets.
    lista.addEventListener('show.bs.dropdown', async (e) => {
        const menu = e.target.parentElement.querySelector('.menu-presets');
        if (!menu) return;
        menu.innerHTML = menuPresetsHtml();
        try {
            await cargarPresets();
            menu.innerHTML = menuPresetsHtml();
        } catch (err) {
            toast(err.message);
        }
    });

    function aplicarPreset(d, id) {
        const preset = (presets || []).find((p) => p.id === id);
        if (!preset) return;
        if (!aplicarAjustes(d, preset.ajustes)) {
            toast(`«${preset.nombre}» es de silueta y «${d.nombre}» no tiene transparencia; no se cambió.`, 'warning');
            return;
        }
        redibujarTarjeta(d);
        cambio();
    }

    async function guardarPreset(d) {
        const ajustes = ajustesDe(d);
        const nombre = (window.prompt('Nombre del preset:') || '').trim();
        if (!nombre) return;
        try {
            await apiJson('presets', { method: 'POST', json: { nombre, ajustes } });
            toast(`Preset «${nombre}» guardado.`, 'success');
            await cargarPresets();
        } catch (e) {
            toast(e.message);
        }
    }

    async function eliminarPreset(id) {
        const preset = (presets || []).find((p) => p.id === id);
        if (!preset || !window.confirm(`¿Eliminar el preset «${preset.nombre}»? Los diseños que ya lo usaron no cambian.`)) return;
        try {
            await apiJson(`presets/${encodeURIComponent(id)}`, { method: 'DELETE' });
            toast('Preset eliminado.', 'success');
            await cargarPresets();
        } catch (e) {
            toast(e.message);
        }
    }

    function aplicarATodos(origen) {
        const otros = estado.disenos.filter((d) => d.id !== origen.id);
        if (!otros.length) return;
        const cuantos = otros.length === 1 ? 'al otro diseño' : `a los otros ${otros.length} diseños`;
        if (!window.confirm(`¿Aplicar los ajustes de «${origen.nombre}» ${cuantos}?\n\nSe copian la forma y los ajustes. `
            + 'No cambian cantidades ni candados; las medidas solo cambian si la forma lo exige.')) return;
        const ajustes = ajustesDe(origen);
        const omitidos = otros.filter((d) => !aplicarAjustes(d, ajustes)).map((d) => d.nombre);
        renderDisenos();
        cambio();
        if (omitidos.length) {
            const nombres = omitidos.length > 5
                ? `${omitidos.slice(0, 5).join(', ')} y ${omitidos.length - 5} más` : omitidos.join(', ');
            toast(`Sin transparencia, no se cambiaron: ${nombres}.`, 'warning');
        }
    }

    new bootstrap.Tooltip(app, { selector: '[data-bs-title]', trigger: 'hover focus' });
    // Al pulsar un botón su explicación se cierra, salvo que sea para saber por qué no se puede.
    app.addEventListener('click', (e) => {
        const boton = e.target.closest('button[data-bs-title]:not([aria-disabled="true"])');
        const ayuda = boton && bootstrap.Tooltip.getInstance(boton);
        if (ayuda) ayuda.hide();
    });

    function ajustesSilueta(d) {
        return {
            ancho_mm: d.ancho_mm, alto_mm: d.alto_mm, ajuste_mm: d.ajuste_mm,
            umbral_alfa: d.umbral_alfa, rellenar_huecos: !!d.rellenar_huecos,
            candado: !!d.candado, ancla: d.ancla || null,
        };
    }

    function mensajeSeparar(d, datos) {
        let mensaje = `¿Separar «${d.nombre}» en ${datos.tarjetas} figuras?\n\nCada figura quedará con cantidad 1.`;
        if (datos.figuras_unidas) {
            const grupos = datos.grupos_unidos > 1 ? ` en ${datos.grupos_unidos} grupos` : '';
            mensaje += `\n\n${datos.figuras_unidas} figuras están unidas por el borde y saldrán juntas${grupos}; baja el ajuste de corte si quieres separarlas.`;
        }
        return `${mensaje}\n\nPodrás deshacer mientras no hagas otro cambio.`;
    }

    function descartarTemporales(ids) {
        apiJson('temporales/descartar', { method: 'POST', json: { ids } }).catch((e) => toast(e.message));
    }

    async function separar(d, boton) {
        const datos = resultado && resultado.disenos && resultado.disenos[d.id];
        if (separando || calculoPendiente() || !datos || datos.tarjetas < 2) return;
        if (!window.confirm(mensajeSeparar(d, datos))) return;
        const ajustes = ajustesSilueta(d);
        const huella = JSON.stringify(ajustes);
        const gen = generacion;
        separando = true;
        boton.disabled = true;
        boton.innerHTML = '<span class="spinner-border spinner-border-sm me-1" role="status"></span>Separando…';
        try {
            const respuesta = await apiJson(`disenos/${encodeURIComponent(d.id)}/separar`, { method: 'POST', json: ajustes });
            const indice = estado.disenos.findIndex((x) => x.id === d.id);
            const original = estado.disenos[indice];
            if (gen !== generacion || !original || original.forma !== 'silueta' || JSON.stringify(ajustesSilueta(original)) !== huella) {
                descartarTemporales(respuesta.figuras.map((f) => f.id));
                toast('El diseño cambió mientras se separaba. Vuelve a intentarlo.', 'warning');
                return;
            }
            const antes = JSON.parse(JSON.stringify(estado.disenos));
            // Al separar de nuevo una figura, las nuevas siguen en el mismo grupo.
            const grupo = original.grupo || original.id;
            const grupoNombre = original.grupo_nombre || original.nombre;
            const figuras = respuesta.figuras.map((f) => Object.assign({}, original, {
                id: f.id, nombre: f.nombre, url_mini: f.url_mini, contenido_px: f.contenido_px, tiene_alfa: true,
                cantidad: 1, ancho_mm: f.ancho_mm, alto_mm: f.alto_mm, proporcion: f.alto_mm / f.ancho_mm,
                ancla: f.alto_mm > f.ancho_mm ? 'alto' : 'ancho',
                temporal: true, grupo, grupo_nombre: grupoNombre, abierto: false,
            }));
            estado.disenos.splice(indice, 1, ...figuras);
            cambio();
            deshacer = { grupo, antes, creadas: figuras.map((f) => f.id) };
            renderDisenos();
        } catch (e) {
            toast(e.message);
        } finally {
            separando = false;
            renderInfoDisenos();
        }
    }

    function deshacerSeparacion() {
        if (!deshacer) return;
        const { antes, creadas } = deshacer;
        // Lo que se haya abierto o cerrado después de separar se respeta.
        const abiertos = new Map(estado.disenos.map((d) => [d.id, d.abierto]));
        antes.forEach((d) => { if (abiertos.has(d.id)) d.abierto = abiertos.get(d.id); });
        estado.disenos = antes;
        descartarTemporales(creadas);
        cambio();
        renderDisenos();
    }

    // Deja el lado mayor del corte final de todas las figuras del grupo en la misma medida.
    function igualarTamano(barra) {
        const figuras = estado.disenos.filter((d) => d.grupo === barra.dataset.grupo);
        const lado = deCm(parseFloat($('[data-lado]', barra).value));
        const minimo = Math.max(...figuras.map((d) => (
            d.forma === 'silueta' ? Math.max(1, 2 * d.ajuste_mm + 0.5) : 5
        )));
        if (!(lado >= minimo && lado <= 1000)) {
            toast(`El lado mayor debe estar entre ${aCm(minimo)} y 100 cm.`);
            return;
        }
        figuras.forEach((d) => {
            const vertical = d.alto_mm > d.ancho_mm;
            const factor = lado / (vertical ? d.alto_mm : d.ancho_mm);
            // Con candado, el cálculo corrige la otra medida para no deformar el dibujo.
            d.ancho_mm = vertical ? redondear(d.ancho_mm * factor, 3) : lado;
            d.alto_mm = vertical ? lado : redondear(d.alto_mm * factor, 3);
            if (d.forma === 'circulo') d.ancho_mm = d.alto_mm = lado;
            d.ancla = vertical ? 'alto' : 'ancho';
            d.proporcion = d.alto_mm / d.ancho_mm;
        });
        cambio();
        renderDisenos();
    }

    async function guardarEnBiblioteca(d, boton) {
        const gen = generacion;
        boton.disabled = true;
        try {
            const datos = await apiJson(`temporales/${encodeURIComponent(d.id)}/guardar`, { method: 'POST' });
            const registro = datos.diseno;
            bibCache.set(registro.id, registro);
            const actual = gen === generacion && disenoPorId(d.id);
            if (!actual) return;
            const anterior = actual.id;
            if (registro.id !== anterior && disenoPorId(registro.id)) {
                toast(`Ya está en la biblioteca como «${registro.nombre}», que ya está en el trabajo; esta tarjeta sigue como temporal.`, 'warning');
                return;
            }
            Object.assign(actual, {
                id: registro.id, nombre: registro.nombre, url_mini: registro.url_mini,
                contenido_px: registro.contenido_px, temporal: false,
            });
            if (registro.duplicado) {
                if (registro.id !== anterior) descartarTemporales([anterior]);
                toast(`Ya estaba en la biblioteca como «${registro.nombre}»; se usa ese diseño.`, 'info');
            } else {
                toast('Guardado en la biblioteca.', 'success');
            }
            // Con el mismo identificador el trabajo guardado sigue igual.
            cambio({ marcar: registro.id !== anterior });
            renderDisenos();
        } catch (e) {
            toast(e.message);
        } finally {
            boton.disabled = false;
        }
    }

    function nuevoDiseno(registro) {
        return Object.assign({}, AJUSTE_DEFECTO, {
            id: registro.id,
            nombre: registro.nombre,
            url_mini: registro.url_mini,
            contenido_px: registro.contenido_px,
            tiene_alfa: !!registro.tiene_alfa,
            ancho_mm: registro.ancho_mm,
            alto_mm: registro.alto_mm,
            proporcion: registro.alto_mm / registro.ancho_mm,
            temporal: !!registro.temporal,
        });
    }

    const btnAvisos = $('#btn-avisos');
    const popAvisos = new bootstrap.Popover(btnAvisos, {
        html: true, trigger: 'click', placement: 'bottom', content: 'Sin avisos', customClass: 'popover-avisos',
        // Cada aviso es un botón que lleva a su tarjeta; el texto ya va escapado.
        allowList: Object.assign({}, bootstrap.Popover.Default.allowList, { button: ['type', 'data-aviso'] }),
    });
    document.addEventListener('click', (e) => {
        if (btnAvisos.contains(e.target) || e.target.closest('.popover-avisos')) return;
        popAvisos.hide();
    });

    // --- Vista previa -------------------------------------------------------

    const tooltipPegatina = $('#tooltip-pegatina');
    let tarjetaSenalada = null; // diseño de la tarjeta bajo el puntero
    let vistaAlAncho = false; // hojas largas ajustadas al ancho
    let vistaDibujada = null;
    let finDestacado = null;

    function marcarPegatinas() {
        $$('.pegatina', previewSvg).forEach((p) => {
            p.classList.toggle('resaltada', p.dataset.id === tarjetaSenalada);
        });
    }

    function ocultarTooltip() {
        tooltipPegatina.classList.add('d-none');
    }

    function irATarjeta(id) {
        const fila = $$('.diseno-fila', lista).find((f) => f.dataset.id === id);
        if (!fila) return;
        $$('.destacada', lista).forEach((f) => f.classList.remove('destacada'));
        fila.classList.add('destacada');
        fila.scrollIntoView({ behavior: 'smooth', block: 'center' });
        clearTimeout(finDestacado);
        finDestacado = setTimeout(() => fila.classList.remove('destacada'), 2500);
    }

    previewSvg.addEventListener('mousemove', (e) => {
        const pegatina = e.target.closest('.pegatina');
        if (!pegatina) {
            ocultarTooltip();
            return;
        }
        const d = disenoPorId(pegatina.dataset.id);
        tooltipPegatina.innerHTML = `<div class="fw-semibold text-truncate">${esc(d ? d.nombre : pegatina.dataset.nombre)}</div>`
            + `<div>${esc(pegatina.dataset.medida)}</div>`;
        tooltipPegatina.classList.remove('d-none');
        // Junto al puntero, sin salirse de la vista previa.
        const caja = previewBox.getBoundingClientRect();
        const x = e.clientX - caja.left + 14;
        const y = e.clientY - caja.top + 14;
        tooltipPegatina.style.left = `${Math.max(4, Math.min(x, caja.width - tooltipPegatina.offsetWidth - 4))}px`;
        tooltipPegatina.style.top = `${Math.max(4, Math.min(y, caja.height - tooltipPegatina.offsetHeight - 4))}px`;
    });
    previewSvg.addEventListener('mouseleave', ocultarTooltip);
    previewSvg.addEventListener('click', (e) => {
        const pegatina = e.target.closest('.pegatina');
        if (pegatina) irATarjeta(pegatina.dataset.id);
    });

    lista.addEventListener('mouseover', (e) => {
        const fila = e.target.closest('.diseno-fila');
        const id = fila ? fila.dataset.id : null;
        if (id === tarjetaSenalada) return;
        tarjetaSenalada = id;
        marcarPegatinas();
    });
    lista.addEventListener('mouseleave', () => {
        tarjetaSenalada = null;
        marcarPegatinas();
    });

    function mensajeVacio(icono, texto) {
        previewSvg.innerHTML = `<div class="preview-vacio"><i class="bi bi-${icono}"></i>${texto}</div>`;
    }

    // Una hoja larga (el alto, al menos el doble del ancho) se ve completa o se puede
    // ajustar al ancho y recorrer con desplazamiento vertical.
    function ajustarVista(svg) {
        const caja = svg && svg.viewBox.baseVal;
        const larga = !!caja && caja.height >= 2 * caja.width;
        const aLoAncho = larga && vistaAlAncho;
        previewBox.classList.toggle('a-lo-ancho', aLoAncho);
        if (svg) svg.style.aspectRatio = aLoAncho ? `${caja.width} / ${caja.height}` : '';
        const boton = $('#btn-ajuste-vista');
        boton.classList.toggle('d-none', !larga);
        boton.setAttribute('aria-pressed', aLoAncho);
        boton.innerHTML = aLoAncho
            ? '<i class="bi bi-zoom-out me-1"></i>Ver completa'
            : '<i class="bi bi-zoom-in me-1"></i>Ajustar al ancho';
    }

    $('#btn-ajuste-vista').addEventListener('click', () => {
        vistaAlAncho = !vistaAlAncho;
        ajustarVista($('svg', previewSvg));
        previewSvg.scrollTop = 0;
        ocultarTooltip();
    });
    previewSvg.addEventListener('scroll', ocultarTooltip);

    function renderVista() {
        const vistas = (resultado && resultado.vistas) || [];
        const total = vistas.length;
        $('#btn-vista-anterior').disabled = estado.vista <= 0 || total === 0;
        $('#btn-vista-siguiente').disabled = estado.vista >= total - 1 || total === 0;
        ocultarTooltip();
        // Redibujar la misma hoja no mueve el desplazamiento; cambiar de hoja la empieza arriba.
        const desplazado = estado.vista === vistaDibujada ? previewSvg.scrollTop : 0;
        vistaDibujada = estado.vista;
        ajustarVista(null);
        const etiqueta = $('#vista-etiqueta');
        etiqueta.textContent = 'Vista previa';
        etiqueta.title = '';
        $('#leyenda').classList.add('invisible');
        if (!estado.disenos.length) {
            previewSvg.innerHTML = '<div class="preview-vacio">Agrega diseños para ver el acomodo</div>';
            return;
        }
        if (faltaPlantilla()) {
            mensajeVacio('file-earmark-ruled', 'Elige una plantilla para ver el acomodo');
            return;
        }
        if (!resultado) return;
        const vista = vistas[estado.vista];
        if (!vista) {
            mensajeVacio('exclamation-circle', estado.disenos.every((d) => d.faltante)
                ? 'Faltan las imágenes de este trabajo' : 'Ningún sticker cabe en la hoja');
            return;
        }
        previewSvg.innerHTML = vista.svg;
        const svg = $('svg', previewSvg);
        if (svg) {
            svg.removeAttribute('width');
            svg.removeAttribute('height');
            if (!svg.getAttribute('preserveAspectRatio')) svg.setAttribute('preserveAspectRatio', 'xMidYMid meet');
        }
        ajustarVista(svg);
        previewSvg.scrollTop = desplazado;
        // Se numeran las hojas distintas, que son las que recorren las flechas.
        const copias = vista.hojas.length;
        etiqueta.textContent = `Hoja ${estado.vista + 1} de ${total}${copias > 1 ? ` · se repite ×${copias}` : ''}`;
        etiqueta.title = `${copias > 1 ? 'Hojas' : 'Hoja'} ${vista.hojas.join(', ')} del trabajo`;
        $('#leyenda').classList.remove('invisible');
        $('#leyenda-sangrado').classList.toggle('d-none', !resultado.usa_sangrado);
        marcarPegatinas();
    }

    function renderAvisos() {
        const avisos = (resultado && resultado.avisos_detalle) || [];
        const numero = $('.n', btnAvisos);
        numero.textContent = avisos.length;
        numero.classList.toggle('d-none', !avisos.length);
        btnAvisos.setAttribute('aria-label', `Avisos: ${avisos.length}`);
        btnAvisos.classList.toggle('sin-avisos', !avisos.length);
        popAvisos.setContent({
            '.popover-body': avisos.length
                ? `<ul class="mb-0 ps-3">${avisos.map((a, i) => `<li class="mb-1">${a.ids.length
                    ? `<button type="button" class="aviso-enlace" data-aviso="${i}">${esc(a.texto)}</button>` : esc(a.texto)}</li>`).join('')}</ul>`
                : 'Sin avisos',
        });
    }

    // Un aviso de varias tarjetas lleva a la siguiente en cada clic.
    const turnoDeAviso = new Map();
    document.addEventListener('click', (e) => {
        const enlace = e.target.closest('[data-aviso]');
        const aviso = enlace && resultado && (resultado.avisos_detalle || [])[Number(enlace.dataset.aviso)];
        if (!aviso) return;
        const ids = aviso.ids.filter((id) => disenoPorId(id));
        if (!ids.length) return;
        const turno = turnoDeAviso.get(aviso.texto) || 0;
        turnoDeAviso.set(aviso.texto, turno + 1);
        popAvisos.hide();
        irATarjeta(ids[turno % ids.length]);
    });

    function renderSugerida() {
        const s = resultado && resultado.sugerencia;
        const mostrar = !!s && estado.tipo === 'sin_corte' && s.orientacion !== estado.hoja.orientacion;
        $('#sugerencia').classList.toggle('d-none', !mostrar);
        if (!mostrar) return;
        $('#sugerencia-texto').textContent = `${s.texto} →`;
        $('#btn-aplicar-orientacion').dataset.orientacion = s.orientacion;
    }

    function renderResultado() {
        renderVista();
        const r = resultado;
        $('#kpi-total').textContent = r ? num(r.total, 0) : (estado.disenos.length ? '—' : '0');
        $('#kpi-por-hoja').textContent = r ? num(r.caben_por_hoja, 0) : '—';
        $('#resumen-por-hoja').title = `Caben por hoja${r && r.caben_detalle ? ` (${r.caben_detalle})` : ''}`;
        $('#kpi-hojas').textContent = r ? num((r.pliegos || []).length, 0) : '—';
        $('#kpi-aprovechamiento').textContent = r && r.aprovechamiento != null ? `${r.aprovechamiento} %` : '—';
        renderSugerida();
        renderInfoDisenos();
        renderAvisos();
        renderCorte();
        renderBloqueo();
        renderBotones();
    }

    function renderBloqueo() {
        const motivo = (resultado && resultado.bloqueo) || '';
        const aviso = $('#aviso-bloqueo');
        aviso.textContent = motivo;
        aviso.classList.toggle('d-none', !motivo);
    }

    function renderCorte() {
        const grupos = (resultado && resultado.grupos) || [];
        const rotulo = '<span class="num-paso">②</span><i class="bi bi-scissors me-1"></i>Corte';
        // Con un solo corte se descarga directo; con varios se elige el grupo.
        $('.pie-corte').innerHTML = grupos.length > 1
            ? `<div class="dropdown dropup">
                <button type="button" class="btn-pf dropdown-toggle" data-bs-toggle="dropdown" data-corte-menu aria-expanded="false">${rotulo}</button>
                <ul class="dropdown-menu dropdown-menu-end">${grupos.map((g, i) => `<li><button type="button" class="dropdown-item" data-exportar="corte" data-grupo="${g.indice}">Grupo ${i + 1} · ${esc(g.etiqueta)}</button></li>`).join('')}</ul>
            </div>`
            : `<button type="button" class="btn-pf" data-exportar="corte" data-grupo="0">${rotulo}</button>`;
    }

    function renderBotones() {
        const listo = resultadoValido && resultado && resultado.total > 0 && estado.disenos.length > 0
            && !resultado.bloqueo && !estado.disenos.some((d) => d.faltante);
        $$('[data-exportar], [data-imprimir], [data-corte-menu], [data-menu-exportar]').forEach((b) => {
            if (b.dataset.ocupado === '1') return;
            b.disabled = !listo;
        });
    }

    function textoAyuda() {
        return '<ol class="mb-0 ps-3">'
            + '<li class="mb-1">Imprime con escala "Tamaño real" (100 %).</li>'
            + '<li class="mb-1">Coloca la hoja impresa en el plotter.</li>'
            + '<li>Abre el archivo de corte en el programa del plotter y verifica que lea las marcas antes de cortar.</li>'
            + '</ol>';
    }

    const popsAyuda = $$('[data-ayuda]').map((b) => new bootstrap.Popover(b, {
        html: true, trigger: 'click', placement: 'top', title: 'Antes de cortar', content: textoAyuda, customClass: 'popover-ayuda',
    }));
    document.addEventListener('click', (e) => {
        if (e.target.closest('[data-ayuda]') || e.target.closest('.popover-ayuda')) return;
        popsAyuda.forEach((p) => p.hide());
    });

    async function descargar(origen) {
        if (origen.disabled) return;
        // Desde un menú, el avance se muestra en el botón que lo abre.
        const boton = origen.classList.contains('dropdown-item')
            ? $('[data-bs-toggle="dropdown"]', origen.closest('.btn-group, .dropdown')) : origen;
        const original = boton.innerHTML;
        boton.dataset.ocupado = '1';
        boton.disabled = true;
        boton.innerHTML = `<span class="spinner-border spinner-border-sm me-1" role="status"></span>${esc(boton.textContent.trim())}`;
        try {
            const grupo = origen.dataset.grupo != null ? `?grupo=${encodeURIComponent(origen.dataset.grupo)}` : '';
            const respuesta = await api(`exportar/${origen.dataset.exportar}${grupo}`, { method: 'POST', json: payload() });
            const blob = await respuesta.blob();
            const nombre = nombreDeDisposicion(respuesta.headers.get('Content-Disposition')) || 'stickers';
            const url = URL.createObjectURL(blob);
            const enlace = document.createElement('a');
            enlace.href = url;
            enlace.download = nombre;
            document.body.appendChild(enlace);
            enlace.click();
            enlace.remove();
            setTimeout(() => URL.revokeObjectURL(url), 1500);
        } catch (e) {
            toast(e.message);
        } finally {
            boton.innerHTML = original;
            delete boton.dataset.ocupado;
            renderBotones();
        }
    }

    async function imprimir(boton) {
        if (boton.disabled) return;
        boton.dataset.ocupado = '1';
        boton.disabled = true;
        toast('En el diálogo elige Escala: Tamaño real (100 %)', 'info');
        try {
            const respuesta = await api('exportar/impresion', { method: 'POST', json: payload() });
            const url = URL.createObjectURL(await respuesta.blob());
            let marco = document.getElementById('pf-print-frame');
            if (!marco) {
                marco = document.createElement('iframe');
                marco.id = 'pf-print-frame';
                marco.style.cssText = 'position:fixed;right:0;bottom:0;width:0;height:0;border:0';
                document.body.appendChild(marco);
            }
            marco.onload = () => {
                try {
                    marco.contentWindow.focus();
                    marco.contentWindow.print();
                } catch (e) {
                    window.open(url, '_blank');
                }
            };
            marco.src = url;
            setTimeout(() => URL.revokeObjectURL(url), 60000);
        } catch (e) {
            toast(e.message);
        } finally {
            delete boton.dataset.ocupado;
            renderBotones();
        }
    }

    document.addEventListener('click', (e) => {
        const boton = e.target.closest('[data-exportar]');
        if (boton) descargar(boton);
        const botonImprimir = e.target.closest('[data-imprimir]');
        if (botonImprimir) imprimir(botonImprimir);
    });

    $$('input[name="tipo"]').forEach((r) => r.addEventListener('change', () => {
        estado.tipo = r.value;
        estado.vista = 0;
        renderModo();
        renderSugerida();
        cambio();
    }));

    $$('input[name="preset"]').forEach((r) => r.addEventListener('change', () => {
        if (r.value === 'personalizada' && estado.hoja.preset !== 'personalizada') {
            const [ancho, alto] = hojaDims();
            estado.hoja.ancho_mm = ancho;
            estado.hoja.alto_mm = alto;
            $('#hoja-ancho').value = aCm(ancho, 1);
            $('#hoja-alto').value = aCm(alto, 1);
        }
        estado.hoja.preset = r.value;
        renderModo();
        cambio();
    }));

    $$('#orientacion [data-orientacion]').forEach((b) => b.addEventListener('click', () => {
        aplicarOrientacion(b.dataset.orientacion);
    }));

    $('#btn-aplicar-orientacion').addEventListener('click', (e) => {
        const o = e.currentTarget.dataset.orientacion;
        if (o) aplicarOrientacion(o);
    });

    const efectos = {
        personalizada() {
            const h = estado.hoja;
            if (h.ancho_mm !== h.alto_mm) h.orientacion = h.ancho_mm > h.alto_mm ? 'horizontal' : 'vertical';
            renderOrientacion();
            renderSugerida();
        },
    };

    $$('[data-estado]').forEach((el) => {
        el.addEventListener('input', () => {
            let valor;
            if (el.type === 'checkbox') valor = el.checked;
            else if (el.type === 'number') {
                valor = parseFloat(el.value);
                if (!Number.isFinite(valor)) return;
                if (el.dataset.cm) valor = deCm(valor);
            } else valor = el.value;
            escribirRuta(el.dataset.estado, valor);
            if (el.dataset.efecto && efectos[el.dataset.efecto]) efectos[el.dataset.efecto]();
            cambio();
        });
    });

    $('#btn-plegar-hoja').addEventListener('click', () => {
        if (avisoDeHoja()) return;
        estado.hojaPlegada = !estado.hojaPlegada;
        guardar(); // se recuerda, pero no es un cambio del trabajo
        renderPasoHoja();
    });

    $('#tarjetas-plantilla').addEventListener('click', (e) => {
        const tarjeta = e.target.closest('button[data-slug]');
        if (!tarjeta || tarjeta.getAttribute('aria-disabled') === 'true') return;
        if (tarjeta.dataset.slug === estado.plantilla) return;
        estado.plantilla = tarjeta.dataset.slug;
        estado.vista = 0;
        renderModo();
        renderSugerida();
        cambio();
    });

    $('#btn-vista-anterior').addEventListener('click', () => {
        if (estado.vista > 0) {
            estado.vista -= 1;
            guardar();
            renderVista();
        }
    });

    $('#btn-vista-siguiente').addEventListener('click', () => {
        const total = ((resultado && resultado.vistas) || []).length;
        if (estado.vista < total - 1) {
            estado.vista += 1;
            guardar();
            renderVista();
        }
    });

    const modalBib = document.getElementById('modal-biblioteca');
    const grid = $('#bib-grid');
    const inputArchivos = $('#bib-archivos');
    const zona = $('#zona-subida');
    let temporizadorBusqueda = null;

    function abrirBiblioteca() {
        seleccion.clear();
        $('#bib-subidas').innerHTML = '';
        renderSeleccion();
        bootstrap.Modal.getOrCreateInstance(modalBib).show();
        cargarBiblioteca();
    }
    $('#btn-abrir-biblioteca').addEventListener('click', abrirBiblioteca);

    $('#bib-buscar').addEventListener('input', () => {
        clearTimeout(temporizadorBusqueda);
        temporizadorBusqueda = setTimeout(cargarBiblioteca, 250);
    });
    $('#bib-orden').addEventListener('change', cargarBiblioteca);

    async function cargarBiblioteca() {
        const id = ++bibPeticion;
        const params = new URLSearchParams({ buscar: $('#bib-buscar').value.trim(), orden: $('#bib-orden').value });
        try {
            const datos = await apiJson(`biblioteca?${params}`);
            if (id !== bibPeticion) return;
            datos.disenos.forEach((r) => bibCache.set(r.id, r));
            renderGrid(datos.disenos);
        } catch (e) {
            if (id === bibPeticion) toast(e.message);
        }
    }

    function renderGrid(registros) {
        $('#bib-vacia').hidden = registros.length > 0;
        const enTrabajo = new Set(estado.disenos.map((d) => d.id));
        grid.innerHTML = registros.map((r) => {
            const usado = enTrabajo.has(r.id);
            const usos = Number(r.usos || 0);
            return `
            <div class="bib-card${seleccion.has(r.id) ? ' sel' : ''}${usado ? ' en-trabajo' : ''}" data-id="${esc(r.id)}">
                <div class="bib-mini"><img src="${esc(r.url_mini)}" alt="" loading="lazy"></div>
                <span class="bib-check"><i class="bi bi-check-lg"></i></span>
                <div class="bib-acciones">
                    <button type="button" data-accion="renombrar" title="Renombrar"><i class="bi bi-pencil"></i></button>
                    <button type="button" class="borrar" data-accion="borrar" title="Borrar"><i class="bi bi-trash"></i></button>
                </div>
                <div class="bib-nombre text-truncate" title="${esc(r.nombre)}">${esc(r.nombre)}</div>
                <div class="small text-muted text-truncate">${usado ? 'En el trabajo' : `${usos} ${usos === 1 ? 'uso' : 'usos'}`}</div>
            </div>`;
        }).join('');
    }

    function renderSeleccion() {
        const boton = $('#btn-agregar-seleccion');
        $('.n', boton).textContent = seleccion.size;
        boton.disabled = seleccion.size === 0;
    }

    grid.addEventListener('click', async (e) => {
        const tarjeta = e.target.closest('.bib-card');
        if (!tarjeta) return;
        const id = tarjeta.dataset.id;
        const registro = bibCache.get(id);
        const accion = e.target.closest('[data-accion]');
        if (accion) {
            e.stopPropagation();
            if (accion.dataset.accion === 'renombrar') await renombrar(registro);
            else await borrar(registro);
            return;
        }
        if (tarjeta.classList.contains('en-trabajo')) return;
        if (seleccion.has(id)) seleccion.delete(id);
        else seleccion.add(id);
        tarjeta.classList.toggle('sel', seleccion.has(id));
        renderSeleccion();
    });

    async function renombrar(registro) {
        if (!registro) return;
        const nombre = window.prompt('Nuevo nombre del diseño:', registro.nombre);
        if (nombre == null || !nombre.trim() || nombre.trim() === registro.nombre) return;
        try {
            const datos = await apiJson(`biblioteca/${encodeURIComponent(registro.id)}`, {
                method: 'PATCH', json: { nombre: nombre.trim() },
            });
            bibCache.set(datos.diseno.id, datos.diseno);
            const d = disenoPorId(registro.id);
            if (d) {
                d.nombre = datos.diseno.nombre;
                guardar();
                const fila = $$('.diseno-fila', lista).find((f) => f.dataset.id === d.id);
                if (fila) {
                    const el = $('.nombre', fila);
                    el.textContent = d.nombre;
                    el.title = d.nombre;
                }
            }
            cargarBiblioteca();
        } catch (e) {
            toast(e.message);
        }
    }

    const MAX_TRABAJOS_EN_AVISO = 15;

    function mensajeBorrar(registro, usan) {
        if (!usan.length) {
            return `¿Borrar "${registro.nombre}" de la biblioteca? Esta acción no se puede deshacer.`;
        }
        const nombres = usan.slice(0, MAX_TRABAJOS_EN_AVISO)
            .map((t) => `• ${t.nombre}${t.cliente ? ` (${t.cliente})` : ''}`);
        if (usan.length > MAX_TRABAJOS_EN_AVISO) nombres.push(`y ${usan.length - MAX_TRABAJOS_EN_AVISO} más`);
        const cuantos = usan.length === 1 ? '1 trabajo guardado' : `${usan.length} trabajos guardados`;
        const esos = usan.length === 1 ? 'ese trabajo lo conserva' : 'esos trabajos lo conservan';
        return `"${registro.nombre}" lo usa${usan.length === 1 ? '' : 'n'} ${cuantos}:\n\n${nombres.join('\n')}`
            + `\n\nSi lo borras, desaparece de la biblioteca, pero ${esos} como imagen temporal.`
            + '\n\n¿Borrar de la biblioteca?';
    }

    async function borrar(registro) {
        if (!registro) return;
        const ruta = `biblioteca/${encodeURIComponent(registro.id)}`;
        try {
            const usan = (await apiJson(`${ruta}/trabajos`)).trabajos || [];
            if (!window.confirm(mensajeBorrar(registro, usan))) return;
            const respuesta = await apiJson(ruta, { method: 'DELETE' });
            bibCache.delete(registro.id);
            seleccion.delete(registro.id);
            renderSeleccion();
            const d = disenoPorId(registro.id);
            if (d && respuesta.temporal) {
                // El archivo sigue existiendo: la tarjeta se queda, ahora como temporal.
                d.temporal = true;
                renderDisenos();
                cambio({ marcar: false });
            } else if (d) {
                estado.disenos = estado.disenos.filter((x) => x.id !== registro.id);
                renderDisenos();
                cambio();
            }
            const n = (respuesta.trabajos || []).length;
            toast(respuesta.temporal
                ? `Borrado de la biblioteca. ${n === 1 ? '1 trabajo guardado lo conserva' : `${n} trabajos guardados lo conservan`} como imagen temporal.`
                : 'Diseño borrado de la biblioteca.', 'success');
            cargarBiblioteca();
        } catch (e) {
            toast(e.message);
        }
    }

    $('#btn-agregar-seleccion').addEventListener('click', () => {
        const existentes = new Set(estado.disenos.map((d) => d.id));
        const habia = estado.disenos.length;
        let agregados = 0;
        seleccion.forEach((id) => {
            const registro = bibCache.get(id);
            if (!registro || existentes.has(id)) return;
            estado.disenos.push(nuevoDiseno(registro));
            agregados += 1;
        });
        seleccion.clear();
        renderSeleccion();
        bootstrap.Modal.getOrCreateInstance(modalBib).hide();
        if (agregados) {
            plegarAlAgregar(estado, habia, avisoDeHoja());
            renderDisenos();
            cambio();
        }
    });

    zona.addEventListener('click', () => inputArchivos.click());
    zona.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            inputArchivos.click();
        }
    });
    ['dragenter', 'dragover'].forEach((tipo) => zona.addEventListener(tipo, (e) => {
        e.preventDefault();
        zona.classList.add('arrastrando');
    }));
    ['dragleave', 'drop'].forEach((tipo) => zona.addEventListener(tipo, (e) => {
        e.preventDefault();
        zona.classList.remove('arrastrando');
    }));
    zona.addEventListener('drop', (e) => subirArchivos(Array.from(e.dataTransfer.files || [])));
    inputArchivos.addEventListener('change', () => {
        subirArchivos(Array.from(inputArchivos.files || []));
        inputArchivos.value = '';
    });

    function itemSubida(nombre, contenedor) {
        const el = document.createElement('div');
        el.className = 'subida-item';
        el.innerHTML = `<div class="d-flex justify-content-between gap-2"><span class="text-truncate">${esc(nombre)}</span><span class="estado text-muted">0%</span></div>`
            + '<div class="progress mt-1"><div class="progress-bar" style="width:0%"></div></div>';
        contenedor.appendChild(el);
        return el;
    }

    function progresoSubida(el, porcentaje) {
        $('.progress-bar', el).style.width = `${porcentaje}%`;
        $('.estado', el).textContent = `${Math.round(porcentaje)}%`;
    }

    function finSubida(el, clase, texto) {
        progresoSubida(el, 100);
        const estadoEl = $('.estado', el);
        estadoEl.className = `estado ${clase}`;
        estadoEl.textContent = texto;
        if (clase === 'text-danger') $('.progress-bar', el).style.background = '#dc3545';
        if (clase === 'text-warning') $('.progress-bar', el).style.background = '#f0ad4e';
    }

    // destino: "biblioteca" (se guarda) o "temporales" (solo para este trabajo).
    function subirArchivo(archivo, destino = 'biblioteca', contenedor = $('#bib-subidas')) {
        const el = itemSubida(archivo.name, contenedor);
        // Se avisa antes de enviar un archivo que el servidor va a rechazar.
        if (archivo.size > MAX_BYTES) {
            const mensaje = `«${archivo.name}» pesa ${enMb(archivo.size)}; el límite es ${enMb(MAX_BYTES)}.`;
            finSubida(el, 'text-danger', mensaje);
            toast(mensaje);
            return Promise.resolve(null);
        }
        return new Promise((resolve) => {
            const xhr = new XMLHttpRequest();
            xhr.open('POST', API + destino);
            xhr.setRequestHeader('X-Requested-With', 'XMLHttpRequest');
            xhr.upload.addEventListener('progress', (e) => {
                if (e.lengthComputable) progresoSubida(el, (e.loaded / e.total) * 95);
            });
            xhr.addEventListener('load', () => {
                if (xhr.status === 413) {
                    let mensaje = 'El archivo supera el límite de subida';
                    try { mensaje = JSON.parse(xhr.responseText).error || mensaje; } catch (e) { /* sin JSON */ }
                    finSubida(el, 'text-danger', mensaje);
                    toast(mensaje);
                    resolve(null);
                    return;
                }
                let datos = null;
                try { datos = JSON.parse(xhr.responseText); } catch (e) { /* sin JSON */ }
                if (xhr.status < 200 || xhr.status >= 300 || !datos || datos.success === false) {
                    const mensaje = (datos && datos.error) || `Error ${xhr.status}`;
                    finSubida(el, 'text-danger', mensaje);
                    toast(`${archivo.name}: ${mensaje}`);
                    resolve(null);
                    return;
                }
                if (datos.errores && datos.errores.length) {
                    finSubida(el, 'text-danger', datos.errores[0].error);
                    toast(datos.errores[0].error);
                    resolve(null);
                    return;
                }
                const registro = (datos.agregados || [])[0];
                if (!registro) {
                    finSubida(el, 'text-danger', 'No se pudo subir');
                    resolve(null);
                    return;
                }
                if (destino === 'biblioteca') bibCache.set(registro.id, registro);
                if (registro.duplicado) finSubida(el, 'text-warning', 'Ya estaba en la biblioteca');
                else finSubida(el, 'text-success', destino === 'biblioteca' ? 'Subido' : 'Agregado');
                resolve(registro);
            });
            xhr.addEventListener('error', () => {
                finSubida(el, 'text-danger', 'Error de red');
                resolve(null);
            });
            const datos = new FormData();
            datos.append('archivos', archivo, archivo.name);
            xhr.send(datos);
        });
    }

    async function subirArchivos(archivos) {
        if (!archivos.length) return;
        const enTrabajo = new Set(estado.disenos.map((d) => d.id));
        for (const archivo of archivos) {
            const registro = await subirArchivo(archivo);
            if (registro && !enTrabajo.has(registro.id)) seleccion.add(registro.id);
        }
        renderSeleccion();
        cargarBiblioteca();
    }

    // --- Agregar imágenes directamente al trabajo -------------------------

    const subidasTrabajo = $('#subidas-trabajo');
    const inputTrabajo = $('#trabajo-archivos');
    let colaSubidas = Promise.resolve();

    // Un archivo a la vez, aunque se suelten varios grupos seguidos.
    function encolar(tarea) {
        colaSubidas = colaSubidas.then(tarea).catch((e) => toast(e.message));
    }

    async function subirAlTrabajo(archivo, destino) {
        const registro = await subirArchivo(archivo, destino, subidasTrabajo);
        // El avance se retira solo; los errores quedan más tiempo.
        const item = subidasTrabajo.lastElementChild;
        setTimeout(() => item.remove(), registro ? 2500 : 8000);
        return registro;
    }

    // gen: el trabajo que estaba abierto al elegir los archivos.
    async function agregarArchivos(archivos, destino, gen) {
        for (const archivo of archivos) {
            if (gen !== generacion) return;
            const registro = await subirAlTrabajo(archivo, destino);
            if (!registro) continue;
            if (gen !== generacion) {
                if (destino === 'temporales') descartarTemporales([registro.id]);
                return;
            }
            if (disenoPorId(registro.id)) {
                toast(`«${registro.nombre}» ya está en el trabajo.`, 'info');
                continue;
            }
            const d = nuevoDiseno(registro);
            const habia = estado.disenos.length;
            estado.disenos.push(d);
            plegarAlAgregar(estado, habia, avisoDeHoja());
            mostrarNuevaTarjeta(d);
            cambio();
        }
    }

    // Cambia la imagen de una tarjeta cuya temporal se borró, conservando sus ajustes.
    async function reemplazarImagen(id, archivo, gen) {
        if (gen !== generacion) return;
        const registro = await subirAlTrabajo(archivo, 'temporales');
        if (!registro) return;
        const d = gen === generacion && disenoPorId(id);
        if (!d || !d.faltante) {
            descartarTemporales([registro.id]);
            return;
        }
        if (d.forma === 'silueta' && !registro.tiene_alfa) {
            descartarTemporales([registro.id]);
            toast(`La tarjeta está en Silueta y «${registro.nombre}» no tiene transparencia. Usa un PNG transparente o cambia antes la forma.`);
            return;
        }
        // Cantidad, medidas, forma, ajustes y candado no se tocan. Con candado, el cálculo
        // respeta la proporción de la imagen nueva según la forma.
        Object.assign(d, {
            id: registro.id, nombre: registro.nombre, url_mini: registro.url_mini,
            contenido_px: registro.contenido_px, tiene_alfa: !!registro.tiene_alfa,
            temporal: true, faltante: false,
        });
        cambio();
        renderDisenos();
    }

    $('#btn-subir-archivo').addEventListener('click', () => inputTrabajo.click());
    inputTrabajo.addEventListener('change', () => {
        const archivos = Array.from(inputTrabajo.files || []);
        inputTrabajo.value = '';
        const gen = generacion;
        if (archivos.length) encolar(() => agregarArchivos(archivos, 'biblioteca', gen));
    });
    inputReemplazo.addEventListener('change', () => {
        const archivo = (inputReemplazo.files || [])[0];
        const id = tarjetaAReemplazar;
        inputReemplazo.value = '';
        const gen = generacion;
        if (archivo && id) encolar(() => reemplazarImagen(id, archivo, gen));
    });

    // Arrastrar y soltar archivos sobre cualquier parte de la pantalla.
    let arrastreInterno = false; // arrastrar una miniatura de la pantalla no es subir un archivo
    let finArrastre = null;
    document.addEventListener('pointerdown', () => { arrastreInterno = false; });
    document.addEventListener('dragstart', () => { arrastreInterno = true; });
    document.addEventListener('dragend', () => { arrastreInterno = false; });

    function esArrastreDeArchivos(e) {
        return !arrastreInterno && !!e.dataTransfer && Array.from(e.dataTransfer.types).includes('Files')
            && !(e.target.closest && e.target.closest('#zona-subida')); // la biblioteca tiene su zona
    }

    const hayDialogo = () => document.body.classList.contains('modal-open');

    // La tarjeta sin imagen que está bajo el puntero, si la hay.
    function tarjetaFaltanteDe(e) {
        return e.target.closest ? e.target.closest('.diseno-fila.faltante') : null;
    }

    function quitarResaltado() {
        app.classList.remove('arrastrando-archivos');
        $$('.encima', app).forEach((el) => el.classList.remove('encima'));
    }

    document.addEventListener('dragover', (e) => {
        if (!esArrastreDeArchivos(e)) return;
        e.preventDefault(); // sin esto el navegador abriría el archivo al soltarlo
        e.dataTransfer.dropEffect = hayDialogo() ? 'none' : 'copy';
        if (hayDialogo()) return;
        quitarResaltado();
        app.classList.add('arrastrando-archivos');
        const tarjeta = tarjetaFaltanteDe(e);
        if (tarjeta) tarjeta.classList.add('encima');
        // dragover se repite mientras se arrastra; al dejar de llegar, se salió de la ventana.
        clearTimeout(finArrastre);
        finArrastre = setTimeout(quitarResaltado, 250);
    });

    document.addEventListener('drop', (e) => {
        if (!esArrastreDeArchivos(e)) return;
        e.preventDefault();
        clearTimeout(finArrastre);
        const tarjeta = tarjetaFaltanteDe(e);
        quitarResaltado();
        const archivos = Array.from(e.dataTransfer.files || []);
        if (hayDialogo() || !archivos.length) return;
        const gen = generacion;
        if (tarjeta) {
            if (archivos.length > 1) {
                toast('Suelta un solo archivo para reemplazar la imagen.', 'warning');
                return;
            }
            const id = tarjeta.dataset.id;
            encolar(() => reemplazarImagen(id, archivos[0], gen));
        } else {
            encolar(() => agregarArchivos(archivos, 'temporales', gen));
        }
    });

    const modalPl = document.getElementById('modal-plantillas');
    const listaPl = $('#lista-plantillas');

    async function recargarPlantillas(avisar) {
        let cargadas = null;
        try {
            cargadas = (await apiJson('plantillas')).plantillas || [];
            plantillasLista = cargadas;
        } catch (e) {
            toast(e.message);
        }
        plantillasCargadas = !!cargadas;
        if (revisarPlantilla(estado, cargadas) === 'no_disponible') {
            if (avisar !== false) toast(AVISOS_PLANTILLA.no_disponible, 'warning');
            estado.plantilla = null;
            estado.vista = 0;
            cambio({ marcar: false }); // las tarjetas no cambian
        }
        renderModo();
        renderListaPlantillas();
    }

    function avisarSinPlantilla() {
        if (revisarPlantilla(estado, null) === 'sin_plantilla') toast(AVISOS_PLANTILLA.sin_plantilla, 'warning');
    }

    function renderListaPlantillas() {
        if (!plantillasLista.length) {
            listaPl.innerHTML = '<div class="text-center text-muted py-3">No hay plantillas.</div>';
            return;
        }
        listaPl.innerHTML = plantillasLista.map((p, i) => {
            const area = p.area || [0, 0, 0, 0];
            const estadoHtml = p.valida
                ? '<span class="badge rounded-pill text-bg-success">Válida</span>'
                : `<span class="badge rounded-pill text-bg-danger">Error</span><div class="small text-danger mt-1">${esc(p.error || 'Plantilla no válida')}</div>`;
            const campos = ['x0', 'y0', 'x1', 'y1'].map((c, j) => `
                <div class="col-6 col-md-2">
                    <div class="st-label">${c} (cm)</div>
                    <input type="number" class="form-control" step="0.01" min="0" data-area="${c}" data-mm="${area[j]}" value="${aCm(area[j])}">
                </div>`).join('');
            return `
            <div class="pl-item" data-slug="${esc(p.slug)}">
                <div class="d-flex align-items-start gap-2">
                    <div class="flex-grow-1 min-w-0">
                        <div class="fw-semibold text-truncate">${esc(p.nombre)}</div>
                        <div class="small text-muted">Hoja ${esc(nombreHojaFisica(p))} · plantilla ${aCm(p.ancho_mm, 1)} × ${aCm(p.alto_mm, 1)} cm</div>
                        <div class="mt-1">${estadoHtml}</div>
                        <div class="campo mt-1">
                            <label class="st-label" for="pl-id-${i}">Template ID</label>
                            <input type="text" class="form-control inp-template-id" id="pl-id-${i}" data-template-id inputmode="numeric" maxlength="10" placeholder="Opcional" autocomplete="off" value="${esc(p.template_id || '')}">
                            <button type="button" class="btn-mini" data-accion="template-id">Guardar</button>
                        </div>
                    </div>
                    <button type="button" class="btn-suave btn-sm" data-bs-toggle="collapse" data-bs-target="#pl-area-${i}" aria-expanded="false">Corregir área</button>
                    <button type="button" class="btn-icono" data-accion="borrar" title="Borrar"><i class="bi bi-trash"></i></button>
                </div>
                <div class="collapse" id="pl-area-${i}">
                    <div class="row g-2 align-items-end pt-3">
                        ${campos}
                        <div class="col-12 col-md-4"><button type="button" class="btn-pf w-100" data-accion="area">Guardar área</button></div>
                    </div>
                </div>
            </div>`;
        }).join('');
    }

    listaPl.addEventListener('click', async (e) => {
        const boton = e.target.closest('[data-accion]');
        if (!boton) return;
        const item = boton.closest('.pl-item');
        const slug = item.dataset.slug;
        const plantilla = plantillasLista.find((p) => p.slug === slug);
        if (boton.dataset.accion === 'borrar') {
            if (!window.confirm(`¿Borrar la plantilla "${plantilla ? plantilla.nombre : slug}"?`)) return;
            try {
                await apiJson(`plantillas/${encodeURIComponent(slug)}`, { method: 'DELETE' });
                toast('Plantilla borrada.', 'success');
                await recargarPlantillas(false);
            } catch (err) {
                toast(err.message);
            }
        } else if (boton.dataset.accion === 'template-id') {
            boton.disabled = true;
            try {
                await apiJson(`plantillas/${encodeURIComponent(slug)}/template-id`, {
                    method: 'POST', json: { template_id: $('[data-template-id]', item).value },
                });
                toast('Template ID guardado.', 'success');
                await recargarPlantillas(false);
            } catch (err) {
                toast(err.message);
            } finally {
                boton.disabled = false;
            }
        } else if (boton.dataset.accion === 'area') {
            const cuerpo = {};
            for (const input of $$('[data-area]', item)) {
                const valor = parseFloat(input.value);
                if (!Number.isFinite(valor)) {
                    toast(`Valor no válido en ${input.dataset.area}.`);
                    return;
                }
                // Sin editar se reenvía el valor exacto en mm, para no redondearlo.
                cuerpo[input.dataset.area] = input.value === input.defaultValue
                    ? Number(input.dataset.mm) : deCm(valor);
            }
            boton.disabled = true;
            try {
                await apiJson(`plantillas/${encodeURIComponent(slug)}/area`, { method: 'POST', json: cuerpo });
                toast('Área actualizada.', 'success');
                await recargarPlantillas(false);
                if (estado.plantilla === slug) programarCalculo();
            } catch (err) {
                toast(err.message);
            } finally {
                boton.disabled = false;
            }
        }
    });

    // Enter en el Template ID lo guarda.
    listaPl.addEventListener('keydown', (e) => {
        if (e.key !== 'Enter' || !e.target.matches('[data-template-id]')) return;
        e.preventDefault();
        $('[data-accion="template-id"]', e.target.closest('.pl-item')).click();
    });

    // Ancho y Alto solo se piden para una hoja personalizada.
    function renderMedidasPlantilla() {
        const libre = $('#pl-hoja').value === 'personalizada';
        $$('.pl-medida').forEach((columna) => {
            columna.classList.toggle('d-none', !libre);
            $('input', columna).required = libre;
        });
    }
    $('#pl-hoja').addEventListener('change', renderMedidasPlantilla);

    $('#pl-archivo').addEventListener('change', (e) => {
        const archivo = e.target.files[0];
        const nombre = $('#pl-nombre');
        if (archivo && !nombre.value.trim()) nombre.value = archivo.name.replace(/\.pdf$/i, '');
    });

    $('#form-plantilla').addEventListener('submit', async (e) => {
        e.preventDefault();
        const form = e.currentTarget;
        const boton = $('#btn-subir-plantilla');
        const original = boton.innerHTML;
        const envio = new FormData(form);
        if (envio.get('hoja_fisica') === 'personalizada') {
            envio.set('hoja_ancho_mm', deCm(parseFloat($('#pl-ancho').value)));
            envio.set('hoja_alto_mm', deCm(parseFloat($('#pl-alto').value)));
        }
        boton.disabled = true;
        boton.innerHTML = '<span class="spinner-border spinner-border-sm"></span>';
        try {
            const datos = await apiJson('plantillas', { method: 'POST', body: envio });
            form.reset();
            renderMedidasPlantilla();
            if (datos.plantilla && datos.plantilla.valida) toast('Plantilla subida.', 'success');
            else toast((datos.plantilla && datos.plantilla.error) || 'La plantilla se guardó pero no es válida.', 'warning');
            await recargarPlantillas(false);
        } catch (err) {
            toast(err.message);
        } finally {
            boton.disabled = false;
            boton.innerHTML = original;
        }
    });

    modalPl.addEventListener('show.bs.modal', () => recargarPlantillas(false));

    async function validarDisenos() {
        if (!estado.disenos.length) return true;
        const gen = generacion;
        const revisados = new Set(estado.disenos.map((d) => d.id));
        let registros;
        try {
            registros = (await apiJson('biblioteca')).disenos || [];
        } catch (e) {
            toast(e.message);
            return false;
        }
        const porId = new Map(registros.map((r) => [r.id, r]));
        registros.forEach((r) => bibCache.set(r.id, r));
        const fueraDeBiblioteca = [...revisados].filter((id) => !porId.has(id));
        if (fueraDeBiblioteca.length) {
            try {
                // Consultarlas registra además que este trabajo las sigue usando.
                const datos = await apiJson('temporales/consultar', { method: 'POST', json: { ids: fueraDeBiblioteca } });
                (datos.disenos || []).forEach((r) => porId.set(r.id, r));
            } catch (e) {
                toast(e.message);
                return false;
            }
        }
        if (gen !== generacion) return false;
        // Si falta una imagen, su tarjeta se conserva para poder reemplazarla.
        estado.disenos.filter((d) => revisados.has(d.id)).forEach((d) => {
            const r = porId.get(d.id);
            if (!r) {
                d.faltante = true;
                return;
            }
            Object.assign(d, {
                nombre: r.nombre, url_mini: r.url_mini, contenido_px: r.contenido_px, tiene_alfa: !!r.tiene_alfa,
                temporal: !!r.temporal, faltante: false,
            });
            if (d.forma === 'silueta' && !d.tiene_alfa) d.forma = 'rectangulo';
        });
        guardar();
        renderDisenos();
        return true;
    }

    // --- Trabajos guardados -------------------------------------------------

    const modalGuardar = document.getElementById('modal-guardar');
    const modalAbrir = document.getElementById('modal-abrir');
    const modalConflicto = document.getElementById('modal-conflicto');
    const listaTrabajos = $('#trabajos-lista');
    let trabajosPeticion = 0;
    let temporizadorTrabajos = null;
    let conflicto = null; // datos del aviso abierto
    let listados = new Map(); // trabajos que muestra la lista
    const modal = (el) => bootstrap.Modal.getOrCreateInstance(el);

    // Cierra un diálogo aunque todavía se esté abriendo.
    function cerrarModal(el) {
        if (el.classList.contains('show')) modal(el).hide();
        else el.addEventListener('shown.bs.modal', () => modal(el).hide(), { once: true });
    }

    function hayCambios() {
        // Una pantalla vacía que nunca se guardó no tiene nada que perder.
        return !!estado.cambios && (estado.disenos.length > 0 || !!estado.trabajo);
    }

    function renderTrabajo() {
        const t = estado.trabajo;
        const nombre = $('#trabajo-nombre');
        nombre.textContent = t ? t.nombre : 'Trabajo sin guardar';
        nombre.title = nombre.textContent;
        const cliente = $('#trabajo-cliente');
        cliente.textContent = (t && t.cliente) || '';
        cliente.classList.toggle('d-none', !cliente.textContent);
        $('#punto-cambios').classList.toggle('d-none', !hayCambios());
        renderRenombrar(t);
        const bloqueado = !estado.disenos.length || guardandoTrabajo;
        $('#btn-guardar-trabajo').disabled = bloqueado;
        $('#btn-guardar-como').disabled = bloqueado;
    }

    // Sin guardar no hay qué renombrar; sin permiso se muestra el motivo.
    function renderRenombrar(t) {
        $('#item-renombrar').classList.toggle('d-none', !t);
        const boton = $('#btn-renombrar');
        const sinPermiso = !!t && !t.puede_renombrar;
        if (sinPermiso === (boton.getAttribute('aria-disabled') === 'true')) return;
        quitarAyudas(boton.parentElement);
        boton.classList.toggle('sin-permiso', sinPermiso);
        if (sinPermiso) {
            boton.setAttribute('aria-disabled', 'true');
            boton.setAttribute('data-bs-title', MOTIVO_SIN_RENOMBRAR);
        } else {
            ['aria-disabled', 'data-bs-title', 'data-bs-original-title', 'aria-label'].forEach((a) => boton.removeAttribute(a));
        }
    }

    function confirmarDescarte() {
        if (!hayCambios()) return true;
        const cual = estado.trabajo ? `«${estado.trabajo.nombre}»` : 'el trabajo sin guardar';
        return window.confirm(`Hay cambios sin guardar en ${cual}.\n\nSi continúas se perderán. ¿Continuar?`);
    }

    // Cambia todo lo que hay en pantalla: otro trabajo o uno nuevo.
    async function reemplazarEstado(nuevo) {
        generacion += 1;
        const gen = generacion;
        clearTimeout(temporizador);
        temporizador = null;
        if (controlador) controlador.abort();
        controlador = null;
        estado = nuevo;
        resultado = null;
        resultadoValido = false;
        deshacer = null;
        ladoPorGrupo.clear();
        subidasTrabajo.innerHTML = '';
        previewSvg.innerHTML = '';
        setCargando(false);
        guardar();
        renderControles();
        renderModo();
        renderDisenos();
        renderResultado();
        renderTrabajo();
        avisarSinPlantilla();
        await Promise.all([recargarPlantillas(true), validarDisenos()]);
        if (gen !== generacion) return;
        renderModo();
        programarCalculo();
    }

    function referenciaDe(t) {
        return {
            id: t.id, nombre: t.nombre, cliente: t.cliente, revision: t.revision,
            puede_renombrar: !!t.puede_renombrar,
        };
    }

    // Nombre, cliente y permiso pueden haber cambiado desde otro equipo. La revisión no se
    // toca: con ella se detecta si lo guardaron después de abrirlo.
    async function refrescarTrabajo() {
        const t = estado.trabajo;
        if (!t) return;
        try {
            const datos = (await apiJson(`trabajos/${encodeURIComponent(t.id)}`)).trabajo;
            if (estado.trabajo !== t) return;
            const { nombre, cliente, puede_renombrar } = datos;
            Object.assign(t, { nombre, cliente, puede_renombrar });
            guardar();
            renderTrabajo();
        } catch (e) { /* si lo eliminaron, se avisa al guardar */ }
    }

    // Guarda lo que hay en pantalla; con id actualiza ese trabajo, sin id crea uno.
    function puedeGuardar() {
        if (!faltaPlantilla()) return true;
        toast('Elige una plantilla antes de guardar.', 'warning');
        return false;
    }

    async function enviarTrabajo({ id, revision, nombre, cliente }) {
        if (guardandoTrabajo || !puedeGuardar()) return false;
        guardandoTrabajo = true;
        renderTrabajo();
        const gen = generacion;
        const edicion = ediciones;
        try {
            const datos = await apiJson(id ? `trabajos/${encodeURIComponent(id)}` : 'trabajos', {
                method: id ? 'PUT' : 'POST',
                json: { nombre, cliente, revision, estado, calculo: payload() },
            });
            const faltan = (datos.faltantes || []).length;
            if (faltan) {
                toast(`Se guardó, pero ${faltan === 1 ? 'falta la imagen de 1 tarjeta' : `faltan las imágenes de ${faltan} tarjetas`}.`, 'warning');
            } else {
                toast(`Trabajo «${datos.trabajo.nombre}» guardado.`, 'success');
            }
            if (gen !== generacion) return true;
            estado.trabajo = referenciaDe(datos.trabajo);
            // Lo cambiado mientras se guardaba sigue pendiente.
            if (edicion === ediciones) estado.cambios = false;
            guardar();
            return true;
        } catch (e) {
            const codigo = e.datos && e.datos.codigo;
            if (gen === generacion && codigo === 'conflicto') {
                mostrarConflicto({ id, nombre, cliente }, e.datos);
                return 'conflicto';
            }
            if (gen === generacion && codigo === 'trabajo_inexistente') {
                if (window.confirm('Este trabajo ya no existe (lo eliminaron desde otro equipo).\n\n¿Guardarlo como nuevo?')) {
                    estado.trabajo = null;
                    estado.cambios = true;
                    guardar();
                    abrirDialogoGuardar({ nombre, cliente });
                    return 'otro';
                }
                return false;
            }
            toast(e.message);
            return false;
        } finally {
            guardandoTrabajo = false;
            renderTrabajo();
        }
    }

    const formGuardar = $('#form-guardar');
    const campoNombre = $('#guardar-nombre');
    const campoCliente = $('#guardar-cliente');

    let renombrando = null; // {id, desdeLista} cuando el diálogo es para renombrar

    function mostrarDialogoNombre(titulo, boton, { nombre = '', cliente = '' }) {
        $('#titulo-guardar').textContent = titulo;
        $('#btn-confirmar-guardar').textContent = boton;
        campoNombre.value = nombre.slice(0, 80);
        campoCliente.value = cliente;
        campoNombre.classList.remove('is-invalid');
        modal(modalGuardar).show();
    }

    function abrirDialogoGuardar(datos = {}) {
        renombrando = null;
        mostrarDialogoNombre('Guardar trabajo', 'Guardar', datos);
    }

    function abrirDialogoRenombrar(t, desdeLista) {
        renombrando = { id: t.id, desdeLista };
        mostrarDialogoNombre('Renombrar trabajo', 'Renombrar', t);
    }

    async function renombrarTrabajo(id, nombre, cliente) {
        try {
            const datos = (await apiJson(`trabajos/${encodeURIComponent(id)}`, { method: 'PATCH', json: { nombre, cliente } })).trabajo;
            if (estado.trabajo && estado.trabajo.id === id) {
                Object.assign(estado.trabajo, {
                    nombre: datos.nombre, cliente: datos.cliente, puede_renombrar: datos.puede_renombrar,
                });
                guardar();
                renderTrabajo();
            }
            toast('Trabajo renombrado.', 'success');
            return true;
        } catch (e) {
            toast(e.message);
            return false;
        }
    }

    modalGuardar.addEventListener('shown.bs.modal', () => campoNombre.select());
    campoNombre.addEventListener('input', () => campoNombre.classList.remove('is-invalid'));
    modalGuardar.addEventListener('hidden.bs.modal', () => {
        // Al renombrar desde la lista se vuelve a ella.
        const volver = renombrando && renombrando.desdeLista;
        renombrando = null;
        if (!volver) return;
        modal(modalAbrir).show();
        cargarTrabajos();
    });

    formGuardar.addEventListener('submit', async (e) => {
        e.preventDefault();
        const nombre = campoNombre.value.trim();
        if (!nombre) {
            campoNombre.classList.add('is-invalid');
            campoNombre.focus();
            return;
        }
        const cliente = campoCliente.value.trim();
        const boton = $('#btn-confirmar-guardar');
        boton.disabled = true;
        const hecho = renombrando
            ? await renombrarTrabajo(renombrando.id, nombre, cliente)
            : await enviarTrabajo({ nombre, cliente });
        boton.disabled = false;
        // Con un error el diálogo se queda para reintentar.
        if (hecho === true) cerrarModal(modalGuardar);
    });

    $('#btn-renombrar').addEventListener('click', (e) => {
        if (e.currentTarget.getAttribute('aria-disabled') === 'true') {
            e.stopPropagation(); // el menú sigue abierto mientras se lee el motivo
            return;
        }
        if (estado.trabajo) abrirDialogoRenombrar(estado.trabajo, false);
    });

    function mostrarConflicto(destino, datos) {
        // Pueden haberlo renombrado además de guardarlo.
        conflicto = Object.assign({}, destino, {
            revision: datos.revision, nombre: datos.nombre || destino.nombre,
            cliente: datos.cliente == null ? destino.cliente : datos.cliente,
        });
        const quien = datos.modificado_por_nombre || 'Alguien';
        $('#conflicto-texto').textContent = `${quien} guardó «${conflicto.nombre}» el ${fechaHora(datos.modificado)}, después de que lo abriste.`;
        modal(modalConflicto).show();
    }

    $('#btn-sobrescribir').addEventListener('click', () => {
        const destino = conflicto;
        conflicto = null;
        // Si vuelven a guardarlo mientras tanto, se avisa otra vez.
        if (destino) modalConflicto.addEventListener('hidden.bs.modal', () => enviarTrabajo(destino), { once: true });
        cerrarModal(modalConflicto);
    });

    $('#btn-conflicto-nuevo').addEventListener('click', () => {
        const destino = conflicto;
        conflicto = null;
        if (destino) {
            modalConflicto.addEventListener('hidden.bs.modal', () => abrirDialogoGuardar({
                nombre: `${destino.nombre} (copia)`, cliente: destino.cliente,
            }), { once: true });
        }
        cerrarModal(modalConflicto);
    });

    $('#btn-guardar-trabajo').addEventListener('click', () => {
        if (!puedeGuardar()) return;
        if (estado.trabajo) enviarTrabajo(estado.trabajo);
        else abrirDialogoGuardar();
    });

    // Cmd/Ctrl + S guarda el trabajo; nunca abre el "Guardar página" del navegador.
    document.addEventListener('keydown', (e) => {
        if (!(e.metaKey || e.ctrlKey) || e.altKey || e.shiftKey || (e.key || '').toLowerCase() !== 's') return;
        e.preventDefault();
        if (e.repeat || document.body.classList.contains('modal-open')) return;
        $('#btn-guardar-trabajo').click(); // deshabilitado (sin diseños o guardando) no hace nada
    });

    $('#btn-guardar-como').addEventListener('click', () => {
        if (!puedeGuardar()) return;
        const t = estado.trabajo;
        abrirDialogoGuardar(t ? { nombre: `${t.nombre} (copia)`, cliente: t.cliente } : {});
    });

    $('#btn-nuevo-trabajo').addEventListener('click', () => {
        if (confirmarDescarte()) reemplazarEstado(estadoInicial());
    });

    function fechaHora(iso) {
        const fecha = new Date(iso);
        return Number.isNaN(fecha.getTime()) ? ''
            : fecha.toLocaleString('es-MX', { dateStyle: 'medium', timeStyle: 'short' });
    }

    async function cargarTrabajos() {
        const peticion = ++trabajosPeticion;
        const params = new URLSearchParams({ buscar: $('#trabajos-buscar').value.trim() });
        try {
            const datos = await apiJson(`trabajos?${params}`);
            if (peticion !== trabajosPeticion) return;
            renderTrabajos(datos.trabajos || [], params.get('buscar'));
        } catch (e) {
            if (peticion === trabajosPeticion) toast(e.message);
        }
    }

    function renderTrabajos(trabajos, buscado) {
        const vacia = $('#trabajos-vacia');
        vacia.hidden = trabajos.length > 0;
        vacia.textContent = buscado ? 'Ningún trabajo coincide con la búsqueda.' : 'Aún no hay trabajos guardados.';
        listados = new Map(trabajos.map((t) => [t.id, t]));
        listaTrabajos.innerHTML = trabajos.map((t) => {
            const abierto = estado.trabajo && estado.trabajo.id === t.id;
            const stickers = `${num(t.total, 0)} ${t.total === 1 ? 'sticker' : 'stickers'}`;
            return `
            <div class="trabajo-item" data-id="${esc(t.id)}" data-nombre="${esc(t.nombre)}">
                <button type="button" class="trabajo-abrir" data-accion="abrir">
                    <span class="trabajo-mini">${t.url_mini ? `<img src="${esc(t.url_mini)}" alt="" loading="lazy">` : '<i class="bi bi-image"></i>'}</span>
                    <span class="min-w-0">
                        <span class="d-block fw-semibold text-truncate">${esc(t.nombre)}${abierto ? ' <span class="etiqueta-temporal">Abierto</span>' : ''}</span>
                        ${t.cliente ? `<span class="d-block small text-truncate">${esc(t.cliente)}</span>` : ''}
                        <span class="d-block small text-muted">${esc(fechaHora(t.modificado))} · Guardado por ${esc(t.modificado_por_nombre || '—')} · ${stickers}</span>
                    </span>
                </button>
                ${t.puede_renombrar ? '<button type="button" class="btn-icono" data-accion="renombrar" title="Renombrar" aria-label="Renombrar"><i class="bi bi-pencil"></i></button>' : ''}
                ${t.puede_eliminar ? '<button type="button" class="btn-icono" data-accion="eliminar" title="Eliminar" aria-label="Eliminar"><i class="bi bi-trash"></i></button>' : ''}
            </div>`;
        }).join('');
    }

    $('#btn-abrir-trabajo').addEventListener('click', () => {
        $('#trabajos-buscar').value = '';
        listaTrabajos.innerHTML = '';
        $('#trabajos-vacia').hidden = true;
        modal(modalAbrir).show();
        cargarTrabajos();
    });

    $('#trabajos-buscar').addEventListener('input', () => {
        clearTimeout(temporizadorTrabajos);
        temporizadorTrabajos = setTimeout(cargarTrabajos, 250);
    });

    listaTrabajos.addEventListener('click', (e) => {
        const boton = e.target.closest('[data-accion]');
        if (!boton) return;
        const { id, nombre } = boton.closest('.trabajo-item').dataset;
        if (boton.dataset.accion === 'eliminar') eliminarTrabajo(id, nombre);
        else if (boton.dataset.accion === 'renombrar') {
            const t = listados.get(id);
            modalAbrir.addEventListener('hidden.bs.modal', () => abrirDialogoRenombrar(t, true), { once: true });
            cerrarModal(modalAbrir);
        } else abrirTrabajo(id);
    });

    async function abrirTrabajo(id) {
        if (!confirmarDescarte()) return;
        try {
            const datos = await apiJson(`trabajos/${encodeURIComponent(id)}`);
            const nuevo = normalizarEstado(datos.estado);
            Object.assign(nuevo, {
                trabajo: referenciaDe(datos.trabajo), cambios: false, vista: 0, hojaPlegada: true,
            });
            cerrarModal(modalAbrir);
            await reemplazarEstado(nuevo);
        } catch (e) {
            toast(e.message);
            cargarTrabajos();
        }
    }

    async function eliminarTrabajo(id, nombre) {
        if (!window.confirm(`¿Eliminar el trabajo guardado «${nombre}»? Esta acción no se puede deshacer.`)) return;
        try {
            await apiJson(`trabajos/${encodeURIComponent(id)}`, { method: 'DELETE' });
            if (estado.trabajo && estado.trabajo.id === id) {
                // Lo que está en pantalla se queda, ahora sin guardar.
                estado.trabajo = null;
                estado.cambios = true;
                guardar();
                renderTrabajo();
            }
            toast('Trabajo eliminado.', 'success');
        } catch (e) {
            toast(e.message);
        }
        cargarTrabajos();
    }

    // El navegador muestra su propio texto al salir o recargar.
    window.addEventListener('beforeunload', (e) => {
        if (!hayCambios()) return;
        e.preventDefault();
        e.returnValue = '';
    });

    async function iniciar() {
        renderControles();
        renderModo();
        renderDisenos();
        renderResultado();
        renderTrabajo();
        avisarSinPlantilla();
        const [, validado] = await Promise.all([recargarPlantillas(true), validarDisenos()]);
        renderModo();
        programarCalculo();
        refrescarTrabajo();
        // La limpieza va después de registrar el uso de este trabajo y no bloquea la pantalla.
        if (validado) apiJson('temporales/limpiar', { method: 'POST' }).catch(() => { /* se reintenta al volver a abrir */ });
    }

    iniciar();
})();
