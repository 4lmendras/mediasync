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
5. RedSync alinea las pistas de audio/subtítulos castellanos desde la fuente actual de biblioteca con el video HD de upgrade. Una corrección de sincronía dudosa espera decisión manual. Si hiciera falta recodificar, conserva AC3 original y añade una pista alternativa; no la reemplaza en silencio.
6. Se genera un candidato en staging y se presenta en la web. La multiplexación final requiere aprobación explícita y conserva todas las pistas originales relevantes.
7. Tras otra aprobación explícita, la operación futura verifica que el archivo de biblioteca no cambió desde su inspección, crea un respaldo, reemplaza de forma atómica y solicita a la instancia *Arr principal una actualización/rescan. Si falla la actualización, restaura el original.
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

El segundo comando solo es necesario si el perfil `worker` está en uso. El worker de esta fase solo procesa solicitudes manuales de prevalidación en modo de lectura; no reclama trabajos de sincronización ni ejecuta RedSync o multiplexado.

## Pendiente antes de automatizar

- Verificar los campos normalizados con más ejemplos y las versiones instaladas de *Arr.
- Validar las parejas detectadas por identidad, distinguir reemplazos de reimportaciones y controlar duplicados antes de crear trabajos.
- Evaluación de resolución y del estado de ambas fuentes.
- Integración real del adaptador RedSync y análisis de pistas.
- Interfaz de revisión para escuchar/comparar muestras y aprobar etapas.
- Multiplexación preservando pistas y AC3 original.
- Sustitución con staging, respaldo, chequeo de cambios concurrentes, rollback y rescan de *Arr.

Hasta completar esos puntos, la configuración solo concede acceso de lectura a las rutas y la API no debe ejecutar acciones sobre ellas.


## Recepción de webhooks (captura inicial)

MediaSync expone endpoints de captura para ambas aplicaciones y roles:

- `POST /integrations/radarr/library/<token>`

- `POST /integrations/radarr/upgrade/<token>`

- `POST /integrations/sonarr/library/<token>`

- `POST /integrations/sonarr/upgrade/<token>`


Genera dos secretos distintos con `openssl rand -hex 32`, guárdalos en el `.env` del despliegue y recrea la API. Configura la URL correspondiente en cada notificación de *Arr. La dirección debe ser accesible desde esos contenedores. No reutilices el token de biblioteca para la instancia de upgrade.


Cada JSON se guarda en SQLite con aplicación, rol, hora, tipo de evento y hash. Reintentos de payloads idénticos se reconocen como duplicados. El tamaño máximo es 1 MiB. Se responde 404 si el token no está configurado o no coincide. Los access logs de Uvicorn están desactivados porque el token forma parte de la URL.


La API normaliza eventos de importación Radarr/Sonarr en `arr_media_sources`: usa TMDb/IMDb para películas y TVDB de serie más temporada/episodio para episodios. Usa `movieFile.path`/`episodeFile.path` y traduce `MEDIASYNC_ARR_LIBRARY_ROOT` a `/media/library` o `MEDIASYNC_ARR_UPGRADE_ROOT` a `/media/upgrade`. Ignora `sourcePath`, que apunta a descargas. Los eventos originales se conservan. La normalización no abre rutas, no crea trabajos ni procesa medios. Consulta los registros normalizados en `GET /api/integrations/sources` y el estado de emparejamiento en `GET /api/integrations/pairs`. Un par queda como awaiting_validation: el endpoint informa de ambas fuentes, pero no crea trabajos ni procesa medios.

El rol library corresponde a las instancias configuradas para administrar únicamente archivos con audio castellano. Esa regla prevalece sobre etiquetas de idioma erróneas o ausentes en Radarr/MediaInfo; por eso el campo library_spanish_audio puede indicar assumed_by_library_role. La inspección posterior aún debe identificar la pista concreta para revisión.


## Prevalidación, mux y reemplazo

Desde la sección Parejas detectadas de la web puedes solicitar una inspección de solo lectura para las parejas que muestran ambos roles. También está disponible la API:

- POST /api/integrations/pairs/{media_key}/validate crea una solicitud en cola. Si ya hay otra en cola o inspeccionándose para esa identidad, devuelve la existente.
- GET /api/integrations/validations lista informes.
- GET /api/integrations/validations/{id} devuelve el informe completo.

Ejemplo para una película: POST /api/integrations/pairs/movie:tmdb:8584/validate. Usa el host y puerto publicados de MediaSync al llamar desde fuera de la red Docker.

El worker valida que los paths mapeados pertenezcan a los montajes de medios permitidos, que el archivo exista y sea legible, y obtiene streams y metadatos con FFprobe y MediaInfo. Conserva la calidad asignada por Radarr/Sonarr y también busca una etiqueta de resolución en el nombre del archivo; contrasta ambas señales con las dimensiones reales. La clasificación contempla encodes panorámicos recortados; si la etiqueta y las dimensiones discrepan, deja una razón de revisión en el informe en vez de decidir automáticamente.

La inspección muestra streams, idiomas declarados, codecs, dimensiones, capítulos y calidad detectada. El rol library garantiza por configuración que la fuente contiene castellano aunque Radarr/Sonarr no lo etiquete bien; la pista concreta se mantiene visible para revisión. Si ambas fuentes son legibles y cumplen los requisitos, MediaSync ejecuta un dry-run de RedSync y conserva comando, JSON y salida para inspección. Todo par termina en `awaiting_review`; no se muxea automáticamente. Si `MEDIASYNC_WORKER_ENABLED=false`, las solicitudes permanecen en cola.

### Decisiones manuales disponibles

1. En la tarjeta de validación revisa ambas fuentes, las dimensiones detectadas y el plan RedSync. `Iniciar sincronización` solo aparece cuando el dry-run concluyó correctamente; la confirmación del navegador aclara que se generará un candidato sin tocar el original. El worker crea el MKV en `var/output/pair-validation-<id>/output/` y lo vuelve a inspeccionar con FFprobe.
2. Revisa el resumen de preservación: contenedor Matroska, dimensiones del video de upgrade, pistas originales del upgrade, pistas de audio/subtítulos de biblioteca y capítulos. Si pasa, el estado cambia a `ready_for_approval`.
3. `Aprobar sustitución y conservar respaldo` es una decisión distinta. Por defecto está bloqueada. Para habilitarla configura `MEDIASYNC_REPLACE_ENABLED=true` y `MEDIASYNC_LIBRARY_READ_ONLY=false`, reconstruye/recrea servicios y verifica los permisos del worker. El worker debe ejecutarse con el mismo UID/GID que poseen los archivos (configurable con `MEDIASYNC_WORKER_UID`/`MEDIASYNC_WORKER_GID`) para preservar propiedad y grupo. Reserva espacio para la copia temporal en la biblioteca.
4. El reemplazo vuelve a comprobar que el archivo original no cambió desde la inspección, verifica el hash del candidato y guarda un respaldo oculto junto al archivo. El reemplazo usa renombres atómicos; si se interrumpe entre ambos renombres, el worker recupera el candidato verificado o restaura el respaldo al reiniciar.

El reemplazo no se habilita hasta que el operador haya revisado una salida staging. Ningún comando de esta guía procesa medios reales por sí solo. Las descargas de `/mnt/storage/descargas` no se montan en MediaSync. El rescan de catálogo vía API de *Arr y la limpieza controlada de staging/respaldo siguen pendientes.
