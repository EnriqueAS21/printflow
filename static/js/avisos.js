// Avisos pasajeros en forma de píldora, abajo al centro. Requiere avisos.css y motion.js.
// mostrarAviso('Texto', 'exito' | 'error' | 'advertencia' | 'info', { accion, clave, duracion })
//   accion:   { texto, alPulsar }, un botón dentro del aviso
//   clave:    un aviso nuevo reemplaza al anterior con la misma clave
//   duracion: milisegundos; 0 = solo se cierra con la X
(function () {
  const TIPOS = {
    exito: 'exito', success: 'exito', error: 'error', danger: 'error',
    advertencia: 'advertencia', warning: 'advertencia', info: 'info',
  };
  const DURACION = { exito: 4000, info: 4000, advertencia: 6000, error: 0 };
  const MAXIMO = 3;

  // Íconos de Lucide (licencia ISC).
  const icono = trazos => '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
    + `stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${trazos}</svg>`;
  const ICONOS = {
    exito: icono('<circle cx="12" cy="12" r="10"/><path d="m9 12 2 2 4-4"/>'),
    error: icono('<circle cx="12" cy="12" r="10"/><path d="m15 9-6 6"/><path d="m9 9 6 6"/>'),
    advertencia: icono('<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/>'
      + '<path d="M12 9v4"/><path d="M12 17h.01"/>'),
    info: icono('<circle cx="12" cy="12" r="10"/><path d="M12 16v-4"/><path d="M12 8h.01"/>'),
  };
  const CERRAR = icono('<path d="M18 6 6 18"/><path d="m6 6 12 12"/>');

  const contenedor = document.getElementById('pfAvisos');

  function cerrar(aviso) {
    if (aviso.dataset.saliendo) return;
    aviso.dataset.saliendo = '1';
    Motion.play(aviso, 'fade', 'leave', { hold: true }).then(() => aviso.remove());
  }

  window.mostrarAviso = function (texto, tipo = 'info', { accion, clave, duracion } = {}) {
    const clase = TIPOS[tipo] || 'info';
    const visibles = [...contenedor.querySelectorAll('.pf-aviso:not([data-saliendo])')];
    const mismo = clave && visibles.find(a => a.dataset.clave === clave);
    if (mismo) {
      mismo.remove();
      visibles.splice(visibles.indexOf(mismo), 1);
    }
    // Sin lugar: sale el más viejo, conservando los errores mientras se pueda.
    while (visibles.length >= MAXIMO) {
      const viejo = visibles.find(a => !a.classList.contains('pf-aviso--error')) || visibles[0];
      viejo.remove();
      visibles.splice(visibles.indexOf(viejo), 1);
    }

    const aviso = document.createElement('div');
    aviso.className = `pf-aviso pf-aviso--${clase}`;
    if (clase === 'error') aviso.setAttribute('role', 'alert');
    if (clave) aviso.dataset.clave = clave;
    aviso.innerHTML = `${ICONOS[clase]}<span class="pf-aviso__texto"></span>`
      + `<button type="button" class="pf-aviso__cerrar" aria-label="Cerrar">${CERRAR}</button>`;
    const parrafo = aviso.querySelector('.pf-aviso__texto');
    parrafo.textContent = texto;
    parrafo.title = texto;   // completo si se recorta a dos líneas
    const botonCerrar = aviso.querySelector('.pf-aviso__cerrar');
    botonCerrar.addEventListener('click', () => cerrar(aviso));
    if (accion) {
      const boton = document.createElement('button');
      boton.type = 'button';
      boton.className = 'pf-aviso__accion';
      boton.textContent = accion.texto;
      boton.addEventListener('click', () => {
        cerrar(aviso);
        accion.alPulsar();
      });
      botonCerrar.before(boton);
    }

    // El tiempo se detiene mientras el puntero (o el dedo) está encima.
    let restante = duracion ?? DURACION[clase];
    let inicio = 0;
    let temporizador = null;
    const correr = () => {
      if (!restante || temporizador !== null) return;
      inicio = Date.now();
      temporizador = setTimeout(() => cerrar(aviso), restante);
    };
    const pausar = () => {
      if (temporizador === null) return;
      clearTimeout(temporizador);
      temporizador = null;
      restante = Math.max(restante - (Date.now() - inicio), 1000);
    };
    aviso.addEventListener('pointerenter', pausar);
    aviso.addEventListener('pointerdown', pausar);
    aviso.addEventListener('pointerleave', correr);
    aviso.addEventListener('pointercancel', correr);

    contenedor.appendChild(aviso);
    Motion.play(aviso, 'up', 'enter');   // con movimiento reducido, motion.js solo desvanece
    correr();
    return aviso;
  };

  // Mensajes flash del servidor.
  contenedor.querySelectorAll('template[data-aviso]').forEach(plantilla => {
    window.mostrarAviso(plantilla.content.textContent.trim(), plantilla.dataset.aviso);
    plantilla.remove();
  });
})();
