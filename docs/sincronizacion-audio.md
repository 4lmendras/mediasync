# Sincronización de audio en MediaSync

## Fuentes y referencia

Una pareja contiene el archivo de biblioteca, que aporta el castellano, y el archivo upgrade, que aporta el vídeo de mayor calidad. La referencia temporal es una pista de audio del propio upgrade. MediaSync prefiere una única pista inglesa, después una única predeterminada, después la única disponible y, si quedan varias, la primera. El informe de extracción registra la elección. La pista castellana se identifica mediante idioma o título, la política de la instancia de biblioteca y, cuando hay ambigüedad, la selección manual.

## Prevalidación

1. FFprobe enumera las pistas y MediaSync comprueba la calidad y las rutas de ambos archivos.
2. MediaSync guarda tamaño, fecha de modificación, dispositivo, inode y una huella de contenido. La huella SHA-256 toma hasta cinco fragmentos de 1 MiB repartidos por el archivo. Permite comparar el mismo medio cuando Docker cambia los identificadores del montaje. No equivale a calcular el hash de todo el archivo.
3. FFmpeg extrae la pista castellana y la pista de referencia a archivos MKA de trabajo mediante copia de flujo. Las fuentes permanecen intactas.
4. RedSync compara ambas pistas con `sync referencia destino --dry-run --json --events-json`. Busca coincidencias acústicas y estima una relación temporal. Las muestras son anclas de comparación, no muestras individuales de la señal de audio.
5. MediaSync muestra desplazamiento, escala, deriva, muestras, residuo, segmentos y huecos. Para avanzar exige al menos cuatro muestras, un mapa válido y un residuo máximo de 100 ms por defecto. El umbral se configura con `MEDIASYNC_AUDIO_MAX_RESIDUAL_MS`.

Por ejemplo, Shanghai Noon produjo 24 muestras, escala aproximada 1,042719, desplazamiento de −180 ms y residuo de 27 ms. La escala indica una diferencia de velocidad compatible con 25 frente a 23,976 fps. El residuo describe el ajuste del mapa a las anclas. No garantiza por sí solo que todas las escenas estén sincronizadas. Conviene revisar diálogos al principio, en el centro y al final.

Las diferencias de montaje pueden producir segmentos o huecos. Si RedSync no encuentra suficientes coincidencias entre idiomas, la pareja queda en revisión. Aumentar el margen de desplazamiento no crea coincidencias acústicas que no existen.

## Render y candidato

Al pulsar **Iniciar sincronización**, el worker vuelve a medir y renderiza el castellano con RedSync. MediaSync exige la verificación de RedSync, comprueba los límites del mapa y contrasta escala y desplazamiento con el análisis aprobado. Una diferencia fuera de tolerancia detiene el flujo.

MKVToolNix crea un candidato en staging con las pistas del upgrade, el castellano sincronizado, una copia del castellano original y los subtítulos de biblioteca. El render puede recodificar el audio sincronizado. La pista castellana original se conserva con su codec. Los subtítulos de biblioteca se incorporan con sus tiempos originales en esta fase y pueden necesitar ajuste independiente.

FFprobe comprueba las pistas, las dimensiones y los capítulos. MediaSync registra la huella del candidato. El portal ofrece entonces la aprobación de sustitución. Si está habilitada y se aprueba, el worker comprueba de nuevo el original, conserva un respaldo y coloca el candidato en la biblioteca. La actualización de Radarr y Plex requiere su propio flujo de actualización de biblioteca.

## Cambios de montaje y validaciones anteriores

Si tamaño y fecha coinciden pero cambian dispositivo o inode, MediaSync compara la huella guardada. Si coincide, continúa. Si difiere o falta la huella de una validación antigua, se necesita una nueva inspección. En el resumen del portal, pulsa **Reinspeccionar fuentes** en una validación que espera revisión. Si está fallida, solicita una nueva desde el catálogo. Si Radarr cambió la ruta, actualiza primero el catálogo.

La lista de validaciones y el contador se actualizan automáticamente cada cinco segundos mientras la página está visible. Una selección o aprobación sigue requiriendo la acción del usuario.


## Advertencias de MKVToolNix

MKVToolNix devuelve 0 al terminar sin advertencias, 1 si terminó con advertencias y 2 ante un error. MediaSync acepta el caso conocido de bytes inválidos al inicio de la copia MP3 original, conserva la advertencia en el portal y continúa con las comprobaciones del candidato. Otras advertencias detienen el flujo. Revisa ambas pistas castellanas antes de aprobar la sustitución. La fuente de biblioteca permanece intacta hasta esa aprobación.

Referencia [códigos de salida de mkvmerge](https://mkvtoolnix.download/doc/mkvmerge.html#exit_codes).
