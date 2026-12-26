# Copiador SD

Copia fotos y videos de la tarjeta de una cámara **Insta360** a tu computadora, uno por uno, con barra de progreso, filtros por fecha y registro de lo que ya se copió.

Los archivos **nunca se suben a internet**: todo ocurre en tu computadora. El programa solo lee de la tarjeta; no borra ni modifica nada en ella.

**[Abrir la versión JavaScript](https://gabom88.github.io/Copy-SD/)** (Chrome o Edge en una computadora)

![Lista de archivos en la versión JavaScript](docs/js-lista.png)

## Por qué existe

Los videos 360° pesan mucho, y pasar un viaje completo desde la microSD puede tardar horas. Al arrastrar toda la carpeta con el Explorador o el Finder, si la copia se corta es difícil saber qué archivos llegaron completos y cuáles faltan.

Copiador SD lo resuelve así:

- **Copia un archivo a la vez.** La tarjeta no tiene que leer varios archivos al mismo tiempo, algo que suele hacerla más lenta.
- **Lleva un registro.** Cada archivo terminado queda anotado, así que siempre sabes qué se copió y qué falta.
- **Continúa donde se quedó.** Si se interrumpe, salta lo ya copiado. Solo se repite el archivo que estaba a medias.
- **Un error no detiene todo.** Si un archivo falla, lo anota, sigue con los demás y te deja reintentarlo después.

No hace que una tarjeta o un lector lentos vayan más rápido: su ventaja es el orden, el control y poder reanudar.

## ¿Qué versión uso?

| | JavaScript (`index.html`) | Python (`python/`) |
|---|---|---|
| Qué necesitas | Chrome o Edge en una computadora | Python 3.8 o más reciente |
| Fecha original de los archivos | Se recupera con un script al terminar | **Se conserva sola** |
| Detecta la tarjeta | Eliges la carpeta | Automático |
| Muestra el espacio libre | No | Sí |
| Safari y Firefox | No | Sí |

Si tienes Python, usa esa versión: no necesita el paso extra de las fechas.

## Qué hace

- Muestra una **gráfica de velocidad en vivo** de los últimos 60 segundos, con una línea punteada cada vez que empieza otro archivo.
- Agrupa los archivos por día y los filtra por fecha y tipo (`.insp`, `.dng`, `.insv`, `.lrv`).
- Reconoce y oculta lo que ya está copiado, así que puedes cancelar y continuar después.
- **Omitir los que den error**: si un archivo falla, lo anota y sigue con el siguiente. Luego los reintentas con «Marcar solo fallidos».
- **Verificar cada archivo**: compara la copia con el original. Es más lento, porque lee todo otra vez.
- Se detiene y avisa si la tarjeta se desconecta o si se llena el disco.
- Guarda el registro en `copiados_checklist.txt`, en la carpeta de destino. Las dos versiones usan el mismo formato.

## Versión JavaScript

1. Abre **https://gabom88.github.io/Copy-SD/** con **Chrome** o **Edge**. Si prefieres usarla sin internet, descarga el proyecto (**Code → Download ZIP**), descomprímelo y abre `index.html`.
2. Conecta la tarjeta a la computadora.
3. En «Copiar desde», elige la tarjeta o su carpeta `DCIM/Camera01`.
4. En «Guardar en», elige o crea una carpeta y acepta el permiso. El navegador no permite usar directamente algunas carpetas del sistema, como Documentos o Descargas; crea una dentro.
5. Marca los archivos y pulsa **Copiar**. No cierres la pestaña hasta que termine.
6. **Ejecuta el script «Restaurar fechas»**, como se explica abajo.

![Copia en curso con la gráfica de velocidad](docs/js-copiando.png)

![Copia terminada, con el aviso para restaurar las fechas](docs/js-fin.png)

## Restaurar las fechas (versión JavaScript)

> **Importante:** los navegadores no pueden conservar la fecha de modificación. Al terminar, los archivos tienen la fecha del día de la copia. Su contenido es idéntico al original.

Durante la copia, la página guarda las fechas originales en `fechas.txt`, dentro de la carpeta de destino. Los scripts leen ese archivo y se las devuelven a cada copia. Solo cambian la fecha, así que tardan segundos.

### Windows

1. Copia `restaurar-fechas/Restaurar fechas.bat` a la carpeta de destino, junto a `fechas.txt`.
2. Ábrelo con doble clic. Si no está junto a `fechas.txt`, te pedirá elegir la carpeta.

Si Windows muestra «Windows protegió su PC», pulsa **Más información → Ejecutar de todas formas**.

### Mac

1. Copia `restaurar-fechas/Restaurar fechas.command` a la carpeta de destino, junto a `fechas.txt`.
2. Ábrelo con doble clic.

Si macOS no te deja abrirlo, escribe `bash` y un espacio en la Terminal, arrastra el script a la ventana y pulsa Enter.

No borres `fechas.txt` hasta haber restaurado las fechas.

## Versión Python

No hay que instalar nada aparte de [Python](https://www.python.org/downloads/).

- **Windows:** doble clic en `python/Copiador SD (Windows).bat`
- **Mac:** doble clic en `python/Copiador SD (Mac).command`
- **Terminal:** `python copiador_web.py` (en Mac, `python3 copiador_web.py`)

Se abre en tu navegador, pero solo responde a tu propia computadora. De inicio guarda los archivos en la carpeta del programa; pulsa **Cambiar…** para elegir otra.

![Lista de archivos en la versión Python](docs/python-lista.png)

![Copia en curso en la versión Python](docs/python-copiando.png)

## Tipos de archivo de Insta360

| Extensión | Qué es |
|---|---|
| `.insp` | Foto 360° |
| `.dng` | Foto RAW, sin procesar, para editar |
| `.insv` | Video 360°. Si viene en par (`_00_` y `_10_`), copia los dos |
| `.lrv` | Vista previa en baja resolución. Se puede omitir |

## Si la copia va muy lenta

- Usa un lector de tarjetas USB 3.0 en lugar de conectar la cámara por USB.
- Conecta el lector directo a la computadora, sin hubs.
- Si sigue lenta o da errores, la tarjeta podría estar fallando: copia primero lo más importante y no la formatees ni la repares antes de tener copias.

## Qué se ha probado

Las dos versiones se probaron en Windows. En Mac todavía no se han probado; si encuentras un problema, abre un *issue*.

## Licencia

[MIT](LICENSE)
