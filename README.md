# PrintFlow Manager

Sistema web para administrar los pedidos de una imprenta: captura, producción, cobro, caja, clientes, productos y etiquetas. Está hecho con Flask, se sirve con Waitress y guarda los datos en PostgreSQL.

## Módulos

| Módulo | Qué hace |
|---|---|
| Tablero | Pedidos por estado; Producción los ve agrupados por fecha de entrega |
| Pedidos | Alta y edición, anticipos y abonos, IVA y datos de factura, comisión por tarjeta, nota en PDF, tickets y mensajes de WhatsApp |
| Clientes | Directorio, historial, saldos y estadísticas |
| Productos | Catálogo, listas de precio y cotización (pieza, paquete, metro, m², rollo o lona, tiempo y precio libre) |
| Caja | Ventas de mostrador, egresos, fondo y corte por periodo |
| Reportes | Ventas, productividad y cartera |
| Configuración | Datos de la nota, procesos de producción y reglas de clasificación |
| Stickers | Acomodo en pliegos, PDF de impresión y archivos de corte |
| Etiquetas | Cola de impresión para una Phomemo M110 |
| Usuarios | Cuentas, perfiles, bitácora y notificaciones |

Hay cuatro roles:

- **Administrador:** acceso completo.
- **Recepción:** pedidos, entregas, operación de caja, clientes, uso del catálogo, stickers y etiquetas.
- **Producción:** solo los pedidos donde es responsable; los marca como terminados y usa stickers y etiquetas.
- **Facturación:** consulta del tablero y de la caja, y etiquetas.

## Requisitos

- Python 3.10 o superior.
- PostgreSQL.
- Opcional: impresora Phomemo M110 con Bluetooth, para las etiquetas.
- Opcional: Windows, para abrir un cajón de dinero conectado a una impresora.
- Opcional: SignCut, para enviar archivos de corte.

## Instalación desde cero

Todos los comandos se ejecutan desde la carpeta del proyecto.

### 1. Entorno de Python y dependencias

```bash
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

### 2. Base de datos vacía

Crea una base vacía. Puedes usar `createdb` o ejecutar en `psql`:

```sql
CREATE DATABASE printflow_db;
```

### 3. Archivo `.env`

```bash
cp .env.example .env            # Windows: copy .env.example .env
```

Edita al menos estas dos variables:

- `SECRET_KEY`: mínimo 32 caracteres. Genera una con `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
- `DATABASE_URL`: por ejemplo `postgresql://usuario:contrasena@localhost:5432/printflow_db`. Si la contraseña tiene caracteres especiales (`@`, `:`, `/`, `#`), codifícalos en formato URL.

El resto de las variables es opcional y está explicado en `.env.example`.

### 4. Primer arranque

```bash
python servidor.py
```

Al arrancar, `create_all` crea las tablas y la secuencia de folios. La consola debe mostrar `Tablas y secuencia de folios verificadas.` Si aparece `Error al conectar con la base de datos`, revisa `DATABASE_URL`: el servidor sigue encendido, pero no podrá trabajar.

### 5. Administrador

En otra terminal, con el entorno activado:

```bash
flask crear-admin
```

Pide nombre, correo y contraseña. Si el correo ya existe, convierte esa cuenta en administrador, la reactiva y cambia su contraseña.

Abre `http://localhost:5001` e inicia sesión.

### 6. Datos iniciales

Una base nueva empieza sin listas de precio y sin el proceso de sistema `Sin clasificar`. La aplicación no los crea al arrancar. Para insertarlos, ejecuta:

```bash
python scripts/migrar_productos.py          # listas de precio "Público" (predeterminada) y "Maquila"
python scripts/migrar_rutas_produccion.py   # proceso "Sin clasificar"
```

Las listas de precio también se pueden crear desde Productos; sin una predeterminada no se puede cotizar del catálogo. `Sin clasificar` es un nombre reservado y no se puede crear desde la interfaz.

### 7. Datos de tu negocio

- En **Configuración → Nota** cambia el nombre, lema, dirección, teléfono, logo, políticas y datos bancarios. Los valores iniciales son los del negocio para el que se creó el sistema.
- El prefijo de los folios (`AC`) y su número de dígitos están en `servicios/folios.py`.
- Crea el resto de las cuentas en **Usuarios**.

## Ejecución

```bash
python servidor.py
```

Waitress escucha en el puerto 5001 en todas las interfaces, así que otros equipos de la red pueden entrar con `http://IP-DEL-SERVIDOR:5001`. El sistema está pensado para una red local de confianza; no lo expongas directamente a internet.

- `WAITRESS_HILOS` define los hilos y el tamaño del pool de conexiones (16 por defecto).
- `URL_BASE` fija la dirección que llevan los códigos QR de las etiquetas.
- Ejecuta un solo proceso: la caché y la cola de impresión viven en memoria.
- `python app.py` usa el servidor de desarrollo de Flask y no es para producción.

## Impresora de etiquetas (opcional)

El controlador está en `pyphomemo/` (proyecto de terceros con licencia MIT):

```bash
pip install ./pyphomemo
phomemo scan                    # muestra la dirección Bluetooth de la impresora
```

En `.env` define `PHOMEMO_CLI` con la ruta completa del ejecutable (`venv/bin/phomemo`, o `venv\Scripts\phomemo.exe` en Windows) y `PHOMEMO_ADDR` con la dirección de la impresora.

Sin impresora, o con `ETIQUETAS_MODO=prueba`, cada etiqueta se guarda como PNG en `etiquetas_prueba/`.

## Respaldos

Respalda juntos:

- La base de datos (`pg_dump`).
- `static/uploads/`: logos y fotos de perfil.
- `instance/`: biblioteca y plantillas de stickers, trabajos de acomodo guardados con sus imágenes y presets.
- `.env`.

## Actualizar una base existente

Los scripts `scripts/migrar_*.py` y `scripts/normalizar_*.py` sirven para actualizar una base creada con una versión anterior. En una instalación nueva no hacen falta, salvo los dos del paso 6 para insertar los datos iniciales. `create_all` crea tablas que faltan, pero no agrega columnas a las que ya existen.

Haz un respaldo y ejecútalos en este orden, con `python scripts/NOMBRE.py`:

| Orden | Script | Cambios | ¿Inserta o modifica datos? |
|---|---|---|---|
| 1 | `migrar_clientes.py` | Liga pedidos con clientes | No; no crea clientes |
| 2 | `migrar_productos.py` | Catálogo y listas de precio | **Inserta** "Público" y "Maquila" (si existen, las reactiva); desactiva "Mayoreo" si no tiene precios |
| 3 | `migrar_iva_comision.py` | Subtotal, IVA y comisión | **Modifica:** copia el total al subtotal donde está en cero |
| 4 | `migrar_factura.py` | Tabla de datos de factura | No |
| 5 | `migrar_cuenta_fiscal.py` | Datos bancarios de la nota | No |
| 6 | `migrar_apartados.py` | Apartados personalizados de la nota | No |
| 7 | `migrar_indices_rendimiento.py` | Índices | No |
| 8 | `migrar_fecha_entregado.py` | Fecha de entregado | **Modifica:** la rellena en pedidos ya entregados |
| 9 | `normalizar_datos.py` | Formato de clientes y pedidos | **Modifica** los datos guardados |
| 10 | `migrar_rutas_produccion.py` | Rutas de producción | **Inserta** "Sin clasificar" y asignaciones vacías en líneas que no tenían |
| 11 | `normalizar_procesos.py` | Nombres de procesos | **Modifica** los nombres |
| 12 | `migrar_comision_mostrador.py` | Comisión en ventas de mostrador | No |

## Pruebas

`pytest` es una dependencia de desarrollo y no está en `requirements.txt`. Se instala con `requirements-dev.txt`, que incluye también las dependencias de la aplicación:

```bash
pip install -r requirements-dev.txt
python -m pytest
```

Las pruebas usan SQLite en memoria y archivos temporales; no necesitan PostgreSQL ni tocan tu base de datos.

## Estructura

| Carpeta | Contenido |
|---|---|
| `modelos/` | Tablas y reglas de cada entidad |
| `servicios/` | Permisos, cotización, reportes, PDF, etiquetas y stickers |
| `rutas/` | Pantallas y API de cada módulo |
| `templates/`, `static/` | Interfaz; las librerías web están en `static/vendor/` y no requieren internet |
| `scripts/` | Migraciones y normalización |
| `tests/` | Pruebas |
| `pyphomemo/` | Controlador de la impresora de etiquetas |
