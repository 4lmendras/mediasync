# Flujo de actualización de biblioteca

## Carpetas y responsabilidades

| Rol | Ruta del host | Contenido | Acceso de MediaSync |
| --- | --- | --- | --- |
| Biblioteca | `/mnt/storage/biblioteca` | Archivo actual administrado por la instancia *Arr principal; ya contiene castellano | Solo lectura: `/media/library` |
| Upgrade | `/mnt/storage/upgrade` | Copia de mayor calidad importada por la instancia *Arr secundaria | Solo lectura: `/media/upgrade` |
| Descargas | `/mnt/storage/descargas` | Archivos brutos/incompletos del cliente de descarga | Sin montar en MediaSync |

El candidato de staging puede estar en otro filesystem. Antes de reemplazar, MediaSync copia el resultado a un temporal en el directorio de biblioteca y verifica su hash; por eso hace falta espacio libre para esa copia. El respaldo y los renombres ocurren junto al original, en el filesystem de biblioteca. Puede contener otro audio, pero su video debe ser al menos 1080p. No se debe asumir que los dos nombres de archivo coinciden.

## Flujo objetivo

1. La instancia principal de Radarr/Sonarr importa y administra la versión castellana en `biblioteca`.
2. MediaSync identifica los archivos por ID de título: ID de película en Radarr; ID de serie más temporada y episodio en Sonarr. El nombre/ruta no es una identidad fiable.
3. Si el archivo de biblioteca está por debajo del umbral configurado, se solicita o busca una versión de calidad alta mediante una instancia *Arr con raíz `upgrade`.
4. MediaSync espera a que la instancia secundaria confirme una importación completa. Comprueba la identidad y la resolución real con FFprobe/MediaInfo, no solo el nombre del release. Si el archivo no cumple el umbral o el emparejamiento es ambiguo, lo pone en revisión.
5. MediaSync identifica la pista castellana de la biblioteca por idioma/título o pide selección manual. La extrae con stream-copy; el audio no se recodifica. RedSync usa ese flujo, los subtítulos del mismo archivo de biblioteca y el video de upgrade. La verificación exige conservar el codec (incluido AC3) y todas las pistas originales de upgrade. Si en el futuro se habilita recodificación, tendrá que añadir otra pista y conservar la AC3 original.
6. Se genera un candidato en staging y se presenta en la web. La multiplexación final requiere aprobación explícita y conserva todas las pistas originales relevantes.
7. Tras otra aprobación explícita, MediaSync verifica que el archivo de biblioteca no cambió, crea un respaldo y reemplaza de forma atómica. La actualización/rescan de la instancia *Arr principal sigue pendiente.
8. La instancia secundaria puede borrar su copia de `upgrade` únicamente después de confirmar que MediaSync terminó y que la biblioteca principal reconoce el resultado.

## Organización de Radarr/Sonarr

Mantén la instancia actual como propietaria de la biblioteca en castellano. Configura una segunda instancia por tipo de contenido (una Radarr HD y/o una Sonarr HD) para seleccionar las fuentes de alta calidad y usar `/mnt/storage/upgrade` como raíz. No hace falta crear una instancia por cada idioma: el idioma de las pistas se decide al inspeccionar los archivos y las pistas españolas se obtienen normalmente del mismo archivo de biblioteca.

En cada aplicación, configura las notificaciones webhook de importación en la URL de captura descrita al final de esta guía. La API valida el token de rol, conserva el JSON original y normaliza identidad y rutas. Las fuentes se agrupan por identidad; aún no se crean trabajos de sincronización.

Para limitar diferencias de rutas, es recomendable que Radarr/Sonarr y el cliente de descargas compartan un montaje de host consistente. El mapeador actual asume que los *Arr ven las raíces como `/data/biblioteca` y `/data/upgrade`; ajusta `MEDIASYNC_ARR_LIBRARY_ROOT` y `MEDIASYNC_ARR_UPGRADE_ROOT` si usan otros prefijos. MediaSync las traduce a `/media/library` y `/media/upgrade`.

## Preparar el host

Antes de iniciar Compose, comprueba que ambos directorios existen. Si no existe todavía la carpeta temporal:

```sh
sudo mkdir -p /mnt/storage/upgrade
```

Si el usuario del contenedor no puede leer los archivos, corrige permisos/grupos en el host para permitir lectura; no des permisos de escritura a MediaSync. Después recrea los servicios para aplicar los bind mounts:

```sh
docker compose up -d --build --force-recreate api
docker compose --profile worker up -d --build --force-recreate worker
```

El segundo comando solo es necesario si el perfil `worker` está en uso. El worker atiende inspecciones y decisiones manuales; extrae audio a staging temporal, prepara un dry-run y solo crea el MKV después de la aprobación.

## Trabajo pendiente

- Hacer una corrida controlada con muestras de audio/video representativas, incluyendo AC3, varios audios castellanos y tags ausentes. No se debe probar inicialmente sobre la biblioteca activa.
- Añadir vista previa auditiva para revisiones dudosas y presentar claramente confianza/offset del resultado RedSync.
- Implementar el caso futuro de recodificación como pista adicional, conservando el audio original, y habilitarlo solo con decisiones explícitas de codec. El flujo actual es stream-copy.
- Añadir actualización/rescan de Radarr/Sonarr tras el reemplazo y limpieza controlada de staging/respaldo.
- Evaluar recuperación de reemplazo ante fallos reales de almacenamiento y operación de respaldos.

Los montajes de origen siguen en solo lectura para API y worker. El worker escribe solo los temporales y candidatos bajo `var/output`; la sustitución está desactivada por defecto.


## Recepción de webhooks (captura inicial)

MediaSync expone endpoints de captura para ambas aplicaciones y roles:

- `POST /integrations/radarr/library/<token>`

- `POST /integrations/radarr/upgrade/<token>`

- `POST /integrations/sonarr/library/<token>`

- `POST /integrations/sonarr/upgrade/<token>`


Genera dos secretos distintos con `openssl rand -hex 32`, guárdalos en el `.env` del despliegue y recrea la API. Configura la URL correspondiente en cada notificación de *Arr. La dirección debe ser accesible desde esos contenedores. No reutilices el token de biblioteca para la instancia de upgrade.


Cada JSON se guarda en SQLite con aplicación, rol, hora, tipo de evento y hash. Reintentos de payloads idénticos se reconocen como duplicados. El tamaño máximo es 1 MiB. Se responde 404 si el token no está configurado o no coincide. Los access logs de Uvicorn están desactivados porque el token forma parte de la URL.


La API normaliza eventos de importación Radarr/Sonarr en `arr_media_sources`: usa TMDb/IMDb para películas y TVDB de serie más temporada/episodio para episodios. Usa `movieFile.path`/`episodeFile.path` y traduce `MEDIASYNC_ARR_LIBRARY_ROOT` a `/media/library` o `MEDIASYNC_ARR_UPGRADE_ROOT` a `/media/upgrade`. Ignora `sourcePath`, que apunta a descargas. Los eventos originales se conservan. La normalización no abre rutas, no crea trabajos ni procesa medios. Consulta los registros normalizados en `GET /api/integrations/sources` y el estado de emparejamiento en `GET /api/integrations/pairs`. Un par queda como awaiting_validation hasta que el usuario solicita su inspección; los webhooks por sí solos no inician procesamiento.

El rol library corresponde a las instancias configuradas para administrar únicamente archivos con audio castellano. Esa regla prevalece sobre etiquetas de idioma erróneas o ausentes en Radarr/MediaInfo; por eso el campo library_spanish_audio puede indicar assumed_by_library_role. La inspección clasifica pistas por tag/título; si aún hay ambigüedad, requiere que el usuario escoja la pista concreta en el portal.


## Prevalidación, mux y reemplazo

Desde las bibliotecas de Radarr/Sonarr puedes solicitar una inspección para las parejas que muestran ambos roles. También está disponible la API:

- POST /api/integrations/pairs/{media_key}/validate crea una solicitud en cola. Si ya hay otra en cola o inspeccionándose para esa identidad, devuelve la existente.
- GET /api/integrations/validations lista informes.
- GET /api/integrations/validations/{id} devuelve el informe completo.

Ejemplo para una película: POST /api/integrations/pairs/movie:tmdb:8584/validate. Usa el host y puerto publicados de MediaSync al llamar desde fuera de la red Docker.

El worker valida que los paths mapeados pertenezcan a los montajes de medios permitidos, que el archivo exista y sea legible, y obtiene streams y metadatos con FFprobe y MediaInfo. Conserva la calidad asignada por Radarr/Sonarr y también busca una etiqueta de resolución en el nombre del archivo; contrasta ambas señales con las dimensiones reales. La clasificación contempla encodes panorámicos recortados; si la etiqueta y las dimensiones discrepan, deja una razón de revisión en el informe en vez de decidir automáticamente.

La inspección no modifica los archivos de origen. Cuando hace falta proponer o medir el audio concreto, extrae solo una pista de trabajo temporal en el volumen de staging con stream-copy. Muestra streams, idiomas declarados, codecs, dimensiones, capítulos y calidad detectada. El rol `library` garantiza por configuración que la fuente contiene castellano aunque Radarr/Sonarr no lo etiquete bien. Si hay una pista claramente identificable, se propone automáticamente; ante ambigüedad, la web exige seleccionar una candidata. El plan RedSync se calcula solo después de seleccionar la pista. Toda pareja queda en `awaiting_review`; el mux no comienza sin aprobación. Si `MEDIASYNC_WORKER_ENABLED=false`, las solicitudes permanecen en cola.

### Decisiones manuales disponibles

1. En la tarjeta revisa las pistas candidatas. Si la selección no fue automática, elige la pista castellana de biblioteca; MediaSync la extrae a MKA temporal sin recodificar y vuelve a calcular el plan RedSync. Los subtítulos se solicitan desde el archivo de biblioteca.
2. Revisa el plan y la fuente de video upgrade. `Iniciar sincronización` solo aparece con pista seleccionada y dry-run exitoso; el worker crea el MKV en `var/output/pair-validation-<id>/output/` y lo inspecciona con FFprobe.
3. Revisa el resumen de preservación: contenedor Matroska, dimensiones del video de upgrade, pistas originales del upgrade, pistas de audio/subtítulos de biblioteca y capítulos. Si pasa, el estado cambia a `ready_for_approval`.
4. `Aprobar sustitución y conservar respaldo` es una decisión distinta. Por defecto está bloqueada. Para habilitarla configura `MEDIASYNC_REPLACE_ENABLED=true` y `MEDIASYNC_LIBRARY_READ_ONLY=false`, reconstruye/recrea servicios y verifica los permisos del worker. El worker debe ejecutarse con el mismo UID/GID que poseen los archivos (configurable con `MEDIASYNC_WORKER_UID`/`MEDIASYNC_WORKER_GID`) para preservar propiedad y grupo. Reserva espacio para la copia temporal en la biblioteca.
5. El reemplazo vuelve a comprobar que el archivo original no cambió desde la inspección, verifica el hash del candidato y guarda un respaldo oculto junto al archivo. El reemplazo usa renombres atómicos; si se interrumpe entre ambos renombres, el worker recupera el candidato verificado o restaura el respaldo al reiniciar.

El reemplazo no se habilita hasta que el operador haya revisado una salida staging. Ningún comando de esta guía procesa medios reales por sí solo. Las descargas de `/mnt/storage/descargas` no se montan en MediaSync. El rescan de catálogo vía API de *Arr y la limpieza controlada de staging/respaldo siguen pendientes.
