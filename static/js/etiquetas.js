// Cada aviso de etiqueta reemplaza al anterior.
const avisoEtiqueta = (mensaje, tipo = 'error') => mostrarAviso(mensaje, tipo, { clave: 'etiqueta' });

async function imprimirEtiquetaCard(btn) {
  const textoOriginal = btn.innerHTML;
  const estiloOriginal = btn.getAttribute('style');
  const restaurar = () => {
    if (estiloOriginal === null) btn.removeAttribute('style');
    else btn.setAttribute('style', estiloOriginal);
    btn.innerHTML = textoOriginal;
    btn.disabled = false;
  };
  const esperar = ms => new Promise(r => setTimeout(r, ms));
  const spinner = texto =>
    `<span class="spinner-border spinner-border-sm me-1"></span> ${texto}`;

  btn.disabled = true;
  btn.innerHTML = spinner('Enviando…');

  let folio = btn.dataset.folio || 'este pedido';
  avisoEtiqueta(`Enviando etiqueta de ${folio} a la impresora…`, 'info');
  let avisoEspera = false;
  try {
    const respuesta = await fetch(btn.dataset.url, {
      method: 'POST',
      headers: { 'X-Requested-With': 'XMLHttpRequest' }
    });
    const datos = await respuesta.json().catch(() => ({}));
    if (!respuesta.ok || !datos.success || !datos.trabajo?.id) {
      throw new Error(
        datos.error || `El servidor respondió con error HTTP ${respuesta.status}.`
      );
    }

    const idTrabajo = datos.trabajo.id;
    folio = datos.trabajo.folio || folio;
    btn.innerHTML = spinner('En espera…');

    const limite = Date.now() + 90000;
    while (Date.now() < limite) {
      await esperar(1500);

      let trabajo;
      try {
        const r = await fetch(`/pedidos/etiquetas/cola/${encodeURIComponent(idTrabajo)}`, {
          headers: { 'X-Requested-With': 'XMLHttpRequest' }
        });
        const d = await r.json().catch(() => ({}));
        if (r.status === 404) throw new Error('El trabajo de impresión ya no existe en la cola.');
        if (!r.ok || !d.success) continue;   // error temporal: seguir consultando
        trabajo = d.trabajo;
      } catch (e) {
        if (e.message.startsWith('El trabajo')) throw e;
        continue;
      }

      if (trabajo.estado === 'Imprimiendo') {
        btn.innerHTML = spinner('Imprimiendo…');
      } else if (trabajo.estado === 'Impreso') {
        btn.style.backgroundColor = 'var(--c-exito)';
        btn.style.borderColor = 'var(--c-exito)';
        btn.style.color = 'var(--c-exito-sobre)';
        if (trabajo.modo === 'prueba') {
          btn.innerHTML = '<i class="bi bi-check-lg me-1"></i>Lista';
          avisoEtiqueta(`Etiqueta de ${folio} lista (la impresora no está activada).`, 'info');
        } else {
          btn.innerHTML = '<i class="bi bi-check-lg me-1"></i>Impresa ✓';
          avisoEtiqueta(`Etiqueta de ${folio} impresa ✓`, 'exito');
        }
        await esperar(3000);
        restaurar();
        return;
      } else if (trabajo.estado === 'Error') {
        restaurar();
        console.error('Error al imprimir etiqueta', folio, trabajo.mensaje);
        avisoEtiqueta(
          `No se pudo imprimir la etiqueta de ${folio}. Revisa que la impresora esté encendida y vuelve a intentar.`
        );
        return;
      } else if (trabajo.estado === 'En cola') {
        btn.innerHTML = trabajo.cola_pausada
          ? '<i class="bi bi-pause-circle me-1"></i>En espera'
          : spinner('En espera…');
        const antes = (trabajo.posicion || 1) - 1;
        if (!avisoEspera && antes > 0) {
          avisoEspera = true;
          avisoEtiqueta(`Etiqueta de ${folio} en espera. Hay ${antes} antes.`, 'advertencia');
        }
      } else {
        restaurar();
        return;
      }
    }

    restaurar();
    console.error('Etiqueta sin confirmar después de 90 s', folio);
    avisoEtiqueta(
      `La etiqueta de ${folio} está tardando. Revisa si salió antes de volver a mandarla.`,
      'advertencia'
    );
  } catch (error) {
    restaurar();
    console.error('Error al imprimir etiqueta', folio, error);
    avisoEtiqueta(
      error instanceof TypeError
        ? 'No se pudo conectar con el sistema. Intenta de nuevo.'
        : `No se pudo imprimir la etiqueta de ${folio}. Revisa que la impresora esté encendida y vuelve a intentar.`
    );
  }
}
