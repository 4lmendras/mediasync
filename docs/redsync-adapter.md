# Adaptador RedSync

MediaSync integra la CLI fijada de RedSync `v0.2.2`. La referencia es el [README oficial de esa versión](https://github.com/720pixel/RedSync/blob/v0.2.2/README.md). El contenedor debe mantener esa versión coherente con la ayuda observada del binario; no se deben añadir opciones por intuición.

## Flujo implementado

1. FFprobe enumera las pistas del archivo de biblioteca y propone la pista castellana por tag `spa`/`es` o título. Si hay una sola coincidencia, se elige; si hay varias, se prefiere AC3 único y luego una única pista predeterminada. Si sigue habiendo duda, la interfaz pide selección manual. La regla de la instancia `library` garantiza que al menos una pista es castellana, aunque el tag pueda faltar o ser erróneo.
2. FFmpeg extrae únicamente la pista elegida a un archivo temporal MKA con `-c:a copy`; no modifica ni recodifica la fuente. La extracción comprueba firma del archivo, índice y codec. Etiqueta el flujo temporal como `spa`, según la política de la instancia.
3. RedSync recibe `--video` desde upgrade, `--audio` desde el MKA temporal y `--subs` desde el archivo de biblioteca, junto con `--keep`. Primero ejecuta `--dry-run --json`; solo una aprobación explícita permite crear el candidato MKV.
4. FFprobe valida formato, dimensiones, pistas, capítulos y codec de la pista castellana. Se comprueba que la orden usada toma subtítulos de biblioteca y que conserva las pistas del video de upgrade. Las carátulas Matroska que FFprobe marca como `attached_pic` se clasifican como arte adjunto, no como una pista de video reproducible que RedSync deba copiar.

La extracción temporal se escribe bajo `var/output/mediasync/pair-validation-<id>/inputs/`; no toca los montajes de origen. El dry-run no crea un MKV final, aunque sí prepara esa pista temporal de trabajo.

## Diagnóstico temporal de audio

FFprobe registra los fps y las duraciones de ambas fuentes. MediaSync mide también la duración exacta de la pista castellana extraída y la compara con la duración del upgrade y con scale, drift_ppm, fps_conversion y fps_stretch del resultado de RedSync. Si detecta fps distintos sin conocer la duración del audio, o una duración de audio incompatible, y el plan no compensa la diferencia, el portal marca la pareja para revisión y bloquea tanto el mux como el reemplazo. El factor nominal se muestra solo como referencia; MediaSync no lo aplica automáticamente porque la duración por sí sola no demuestra que dos ediciones compartan la misma línea temporal.

## Política de audio y AC3

El camino actual es **stream-copy**: no hay recodificación automática. Si la pista elegida es AC3, el MKA temporal y el candidato deben conservar el codec AC3; la verificación falla si no aparece la pista seleccionada con su codec. RedSync mantiene las pistas originales de upgrade por `--keep`.

Si en el futuro hiciera falta recodificar, se deberá añadir la pista recodificada como una alternativa separada y mantener intacta la pista AC3 original. Nunca se reemplazará silenciosamente. Ese camino no se habilita hasta tener selección explícita de codec, nombre/tags diferenciados y verificaciones propias.

## Resultados y seguridad

- Las llamadas usan `subprocess` con argumentos separados (`shell=False`), captura de salida y timeout.
- Los logs registran la fase, el código de salida y el resumen temporal; el comando detallado solo aparece en `DEBUG`.
- No se ejecuta mux sin un dry-run exitoso y una aprobación web.
- La sustitución de biblioteca requiere otra aprobación y sigue desactivada por defecto.
- No se han ejecutado archivos multimedia reales como parte de esta actualización.
