// Reemplaza window.confirm (los avisos están en avisos.js):
// const ok = await pfConfirmar({ titulo, mensaje, aceptar, cancelar, peligro });  // true | false
(function () {
    let pendiente = null;   // { resolver, resultado }

    window.pfConfirmar = function (opciones = {}) {
        const modal = document.getElementById('modalConfirmar');
        if (!modal || !window.bootstrap?.Modal) {
            // Sin el modal no hay forma de preguntar: se cancela en vez de actuar a ciegas.
            return Promise.resolve(false);
        }
        if (pendiente) pendiente.resolver(false);
        return new Promise(resolver => {
            const instancia = bootstrap.Modal.getOrCreateInstance(modal, { backdrop: 'static' });
            const estado = { resolver, resultado: false };
            pendiente = estado;
            modal.classList.toggle('pf-confirmar-peligro', opciones.peligro === true);
            document.getElementById('confirmarTitulo').textContent = opciones.titulo || 'Confirmar';
            document.getElementById('confirmarMensaje').textContent = opciones.mensaje || '';
            document.getElementById('confirmarAceptar').textContent = opciones.aceptar || 'Aceptar';
            document.getElementById('confirmarCancelar').textContent = opciones.cancelar || 'Cancelar';

            const aceptar = () => { estado.resultado = true; instancia.hide(); };
            const cancelar = () => { instancia.hide(); };
            const botonAceptar = document.getElementById('confirmarAceptar');
            const botonCancelar = document.getElementById('confirmarCancelar');
            const teclas = evento => {
                if (evento.key === 'Escape') { evento.preventDefault(); cancelar(); }
            };
            const alOcultar = () => {
                botonAceptar.removeEventListener('click', aceptar);
                botonCancelar.removeEventListener('click', cancelar);
                modal.removeEventListener('keydown', teclas);
                modal.removeEventListener('hidden.bs.modal', alOcultar);
                if (pendiente === estado) pendiente = null;
                resolver(estado.resultado);
            };
            botonAceptar.addEventListener('click', aceptar);
            botonCancelar.addEventListener('click', cancelar);
            modal.addEventListener('keydown', teclas);
            modal.addEventListener('hidden.bs.modal', alOcultar);
            modal.addEventListener('shown.bs.modal', () => botonCancelar.focus(), { once: true });
            instancia.show();
        });
    };
})();
