// Reglas de la pantalla que no dependen del navegador: ajustes iniciales, paso Hoja y
// conversión de lo guardado con versiones anteriores.
// El servidor aplica la misma regla de versión en servicios/stickers/migracion.py.
(function (raiz) {
    'use strict';

    // Versión de los campos de cada tarjeta. 2: "redondeado" es un rectángulo con radio.
    const VERSION = 2;
    const RADIO_V1_MM = 3;
    const AJUSTE_DEFECTO = {
        cantidad: 1, forma: 'rectangulo', modo: 'cubrir', sangrado_mm: 1.5, padding_mm: 2,
        radio_esquina_mm: 0, ajuste_mm: -1.5, color_fondo: null, candado: true, ancla: null,
        umbral_alfa: 20, rellenar_huecos: true,
    };

    const TIPO_INICIAL = 'sin_corte'; // un trabajo nuevo es de solo impresión

    // Una pantalla sin diseños ni trabajo abierto empieza como un trabajo nuevo.
    function alEntrar(estado) {
        if (!estado.disenos.length && !estado.trabajo) estado.tipo = TIPO_INICIAL;
        return estado;
    }

    // Por qué hay que elegir plantilla, o null. No cambia el estado ni sus tarjetas.
    // plantillas es null cuando no se pudo cargar la lista: entonces no se descarta la elegida.
    function revisarPlantilla(estado, plantillas) {
        if (estado.tipo !== 'con_corte') return null;
        // Los trabajos con las marcas propias ya no se pueden hacer desde la pantalla.
        if (!estado.plantilla) return estado.disenos.length ? 'sin_plantilla' : null;
        const disponible = !plantillas || plantillas.some((p) => p.slug === estado.plantilla && p.valida);
        return disponible ? null : 'no_disponible';
    }

    const HOJAS_FISICAS = { carta: 'Carta', tabloide: '12×18' };
    const TITULOS_PLANTILLA = { tabloide: 'Tabloide con corte', carta: 'Carta con corte' };

    // Medida de una hoja de plantilla personalizada: "30 × 127 cm".
    function medidaCm(anchoMm, altoMm) {
        const cm = (mm) => (Number(mm) / 10).toFixed(1).replace(/\.0$/, '');
        return `${cm(anchoMm)} × ${cm(altoMm)} cm`;
    }

    // Cómo se nombra una plantilla: las de tamaño fijo por su hoja; las personalizadas
    // por el nombre que se escribió, seguido de la medida.
    function nombrePlantilla(p) {
        if (p.hoja_fisica === 'personalizada') {
            return { titulo: p.nombre, detalle: medidaCm(p.hoja_ancho_mm, p.hoja_alto_mm) };
        }
        return { titulo: TITULOS_PLANTILLA[p.hoja_fisica] || 'Con corte', detalle: p.nombre };
    }

    // El paso Hoja no se pliega mientras haya algo que atender en él.
    function hojaConAviso(estado, sinPlantillas) {
        return estado.tipo === 'con_corte' && (!estado.plantilla || !!sinPlantillas);
    }

    // Se pliega solo al agregar el primer diseño; habia: cuántos había antes.
    function plegarAlAgregar(estado, habia, conAviso) {
        if (!habia && estado.disenos.length && !conAviso) estado.hojaPlegada = true;
    }

    // Lo que se lee con el paso Hoja plegado.
    function resumenHoja(estado, plantillas) {
        const cm = (mm, decimales) => (Number(mm) / 10).toFixed(decimales);
        if (estado.tipo === 'con_corte') {
            const p = (plantillas || []).find((x) => x.slug === estado.plantilla);
            let titulo = 'Con corte';
            if (p) {
                const { titulo: nombre, detalle } = nombrePlantilla(p);
                titulo = p.hoja_fisica === 'personalizada' ? `${nombre} ${detalle}` : nombre;
            }
            return `${titulo} · sep. ${cm(estado.separacion_mm, 2)}`;
        }
        const h = estado.hoja;
        const tamano = h.preset === 'personalizada'
            ? `${cm(h.ancho_mm, 1)} × ${cm(h.alto_mm, 1)} cm`
            : `${HOJAS_FISICAS[h.preset] || HOJAS_FISICAS.carta} ${h.orientacion}`;
        return `Solo impresión · ${tamano} · margen ${cm(h.margen_mm, 2)}`;
    }

    // Ajuste de corte inicial según la forma: positivo deja borde blanco.
    const ajusteInicial = (forma) => (forma === 'silueta' ? 2 : AJUSTE_DEFECTO.ajuste_mm);

    // version: la del estado o trabajo del que viene la tarjeta (sin ella es la 1).
    function migrarDiseno(guardado, version) {
        const d = Object.assign({}, AJUSTE_DEFECTO, guardado);
        // Antes del ajuste de corte se usaba "borde"; se convierte sin cambiar lo que imprime.
        if (guardado.ajuste_mm === undefined) {
            if (d.forma === 'silueta') {
                d.ajuste_mm = guardado.borde_mm === undefined ? ajusteInicial('silueta') : guardado.borde_mm;
            } else {
                // En las demás formas "borde" no se usaba; el sangrado ya cortaba dentro del dibujo.
                d.ajuste_mm = d.modo === 'ajustar' ? 0 : -d.sangrado_mm;
                // "Estirar" deforma: se conserva igual abriendo el candado.
                if (d.modo === 'estirar') d.candado = false;
                if (d.forma === 'circulo') d.alto_mm = d.ancho_mm;
            }
        }
        if (!(version >= VERSION)) {
            if (d.forma === 'redondeado') {
                d.forma = 'rectangulo';
                if (guardado.radio_esquina_mm === undefined) d.radio_esquina_mm = RADIO_V1_MM;
            } else {
                d.radio_esquina_mm = 0; // antes se ignoraba en las demás formas
            }
        }
        delete d.borde_mm;
        delete d.proporcion_dibujo;
        return d;
    }

    const api = {
        VERSION, TIPO_INICIAL, AJUSTE_DEFECTO, ajusteInicial, alEntrar, revisarPlantilla, migrarDiseno,
        HOJAS_FISICAS, TITULOS_PLANTILLA, hojaConAviso, plegarAlAgregar, resumenHoja, medidaCm, nombrePlantilla,
    };
    if (typeof module === 'object' && module.exports) module.exports = api;
    else raiz.StickersMigracion = api;
})(this);
