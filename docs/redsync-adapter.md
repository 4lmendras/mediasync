# Adaptador RedSync

Consulta también la [guía del proceso de sincronización](sincronizacion-audio.md).

MediaSync integra la CLI fijada de RedSync `v0.2.2`. La referencia es el [README oficial de esa versión](https://github.com/720pixel/RedSync/blob/v0.2.2/README.md). El contenedor debe mantener esa versión coherente con la ayuda observada del binario; no se deben añadir opciones por intuición.

## Flujo implementado

1. FFprobe enumera las pistas del archivo de biblioteca y propone la pista castellana por tag `spa`/`es` o título. Si hay una sola coincidencia, se elige; si hay varias, se prefiere AC3 único y luego una única pista predeterminada. Si sigue habiendo duda, la interfaz pide selección manual. La regla de la instancia `library` garantiza que al menos una pista es castellana, aunque el tag pueda faltar o ser erróneo.
2. FFmpeg extrae únicamente la pista elegida a un archivo temporal MKA con `-c:a copy`; no modifica ni recodifica la fuente. La extracción comprueba firma del archivo, índice y codec. Etiqueta el flujo temporal como `spa`, según la política de la instancia.
3. Se extrae mediante copia de flujo una pista de referencia del upgrade (primero una pista inglesa única; si no existe, la única predeterminada o la única disponible). RedSync `sync referencia target --dry-run --json --events-json` compara esa pista con el castellano de biblioteca. La interfaz muestra desplazamiento, escala, deriva, número de muestras/anclas, residuo, segmentos y huecos.
4. El flujo automático inicial acepta mapas con al menos cuatro muestras, al menos un segmento y residuo no superior a `MEDIASYNC_AUDIO_MAX_RESIDUAL_MS` (100 ms por defecto). Escala y desplazamiento no se fijan manualmente: se toman del mapa medido por RedSync. Los pares sin anclas o con residuo excesivo permanecen para revisión manual.
5. Tras aprobación web, RedSync vuelve a renderizar el audio castellano usando el mismo par de pistas y guarda el plan verificado. MediaSync exige que la verificación de RedSync pase y que el mapa del render coincida con el revisado. Después MKVToolNix crea un candidato con todas las pistas del upgrade, el audio castellano sincronizado, una copia del castellano original sin sincronizar y los subtítulos de biblioteca. FFprobe comprueba pistas, capítulos, codec, idioma y nombres de ambas versiones castellanas antes de ofrecer el candidato.

La extracción temporal se escribe bajo `var/output/mediasync/pair-validation-<id>/inputs/`; no toca los montajes de origen. El dry-run no crea un MKV final, aunque sí prepara esa pista temporal de trabajo.

## Diagnóstico temporal de audio

La referencia del mapa es el audio del propio archivo upgrade; el castellano se trata como target. Así el cálculo no depende de que ambos idiomas compartan diálogo. RedSync busca anclas acústicas comunes y puede devolver offset, deriva lineal o segmentos. La diferencia de fps de vídeo se muestra como contexto, pero no bloquea ni determina el audio: el audio puede tener un offset propio aunque los vídeos tengan fps iguales.

## Política de audio y AC3

El camino actual es **stream-copy** para extraer ambas fuentes; el render sincronizado usa las opciones de salida predeterminadas de RedSync. El candidato conserva siempre la pista original de castellano aparte de la pista sincronizada. Si el render necesita cambiar codec, la original sigue presente con su codec; no se sustituye en silencio. El upgrade también mantiene todas sus pistas.

Si en el futuro hiciera falta recodificar, se deberá añadir la pista recodificada como una alternativa separada y mantener intacta la pista AC3 original. Nunca se reemplazará silenciosamente. Ese camino no se habilita hasta tener selección explícita de codec, nombre/tags diferenciados y verificaciones propias.

## Resultados y seguridad

- Las llamadas usan `subprocess` con argumentos separados (`shell=False`), captura de salida y timeout.
- Los logs registran la fase, el código de salida y el resumen temporal; el comando detallado solo aparece en `DEBUG`.
- No se renderiza audio ni se ejecuta mux sin un dry-run exitoso, cuatro anclas como mínimo y una aprobación web.
- La sustitución de biblioteca requiere otra aprobación y sigue desactivada por defecto.
- No se han ejecutado archivos multimedia reales como parte de esta actualización.
