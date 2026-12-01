# Despliegue Docker en Ubuntu Server

## Qué incluye

`Dockerfile` usa `python:3.12-slim-bookworm` como base común. La imagen final de API contiene solo Python y MediaSync. La variante `worker` añade FFmpeg/FFprobe, MKVToolNix, MediaInfo y RedSync `v0.2.2`. RedSync se compila desde el tag upstream fijado en una etapa de construcción Go y solo el binario y sus avisos de licencia pasan a la imagen final. Compose define ambos servicios, pero el worker va en un perfil opcional para que el despliegue normal no descargue ni arranque el contenedor multimedia hasta que haga falta:

- `api`: FastAPI/HTMX, con SQLite y datos persistentes montados.
- `worker`: servicio separado opcional (`worker` profile), para validaciones manuales; ejecuta dry-run y mux únicamente después de aprobación web.

Debian Slim es una base más ligera que la imagen Ubuntu inicial, con glibc para mantener compatibilidad amplia con binarios Linux. Alpine puede reducir más el sistema base, pero usa musl; la documentación actual de RedSync no especifica compatibilidad musl, así que no lo elegimos antes de verificar el binario instalado. El tamaño final del worker estará dominado en gran parte por las herramientas multimedia.

La versión de RedSync puede cambiarse con `REDSYNC_VERSION` en `.env`, que por defecto apunta a `v0.2.2`. La build instala el binario y el adaptador usa la CLI fijada para dry-run y mux aprobado. Comprueba la ayuda y `doctor` del binario dentro del contenedor al actualizar RedSync.

## Preparar y arrancar

Desde el directorio del proyecto, en un Ubuntu Server con Docker Engine y el complemento Compose ya instalado:

```sh
cp .env.example .env
mkdir -p var/data var/work var/output var/logs
sudo chown -R 10001:10001 var/data var/work var/output var/logs
docker compose up -d --build
```

Este modo construye y arranca solo la API ligera. Para incluir el worker opcional que procesará la cola manual de validación:

```sh
docker compose --profile worker up -d --build
```

Por defecto, la aplicación solo se publica en `127.0.0.1:8080` del host. `.env` permite ajustar `MEDIASYNC_BIND_IP` y `MEDIASYNC_BIND_PORT` (dirección y puerto del host), y `MEDIASYNC_PORT` (puerto de Uvicorn dentro del contenedor). Uvicorn escucha en `0.0.0.0` dentro del contenedor para recibir conexiones de Docker; la publicación se limita a la IP indicada en `MEDIASYNC_BIND_IP`. Para acceso LAN, usa la IP LAN asignada al servidor y limita el firewall a la subred local.

Para habilitar **Opciones**, define `MEDIASYNC_SETTINGS_PASSWORD` y una `MEDIASYNC_CREDENTIALS_KEY` de Fernet en `.env`. Genera la clave de cifrado una sola vez con:

```sh
python3 -c 'import base64,secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())'
```

Conserva la clave de cifrado junto a la copia de seguridad de `var/data`: las API keys configuradas desde la web se guardan cifradas en SQLite. La pantalla está protegida por HTTP Basic. Como el Compose publica HTTP, usa la pantalla solo desde una LAN de confianza o a través de un proxy HTTPS. En **Opciones** puedes guardar las URL y API keys de Radarr/Sonarr de biblioteca y upgrade; **Consultar catálogos ahora** realiza consultas de lectura y persiste un snapshot en SQLite. La API key vacía conserva la clave guardada; marca su casilla para borrarla.

El nivel de registro predeterminado es `INFO`. Para diagnósticos más detallados, configura `MEDIASYNC_LOG_LEVEL=DEBUG` en `.env` y recrea los servicios. Los mensajes llevan el nivel `INFO`, `DEBUG` o `ERROR`; no se registra el contenido completo de los webhooks ni las API keys.

Consultar estado y registros:

```sh
docker compose ps
docker compose logs -f api
```

Si no activaste el perfil `worker`, consulta solo `api` en el comando anterior.

Con el perfil activo, usa `docker compose --profile worker logs -f api worker`.

Actualizar la imagen tras cambiar el código:

```sh
docker compose up -d --build
```

## Persistencia y archivos de medios

Los bind mounts `./var/data`, `./var/work`, `./var/output` y `./var/logs` sobreviven a la recreación de contenedores. Haz copias de seguridad de `var/data` con la aplicación detenida para obtener una copia SQLite consistente.

Compose monta `/mnt/storage/biblioteca` en `/media/library` y `/mnt/storage/upgrade` en `/media/upgrade`, ambos de solo lectura, para API y worker. Si los directorios del host son distintos, configura `MEDIASYNC_LIBRARY_HOST` y `MEDIASYNC_UPGRADE_HOST` en `.env`. Compose no creará por accidente esos directorios si faltan: créalos primero en el servidor. No se monta `/mnt/storage/descargas`; MediaSync debe recibir archivos ya importados y estables desde Radarr/Sonarr, no archivos incompletos del cliente de descarga.

Las instancias *Arr representan roles, no bibliotecas por idioma: la instancia existente administra /mnt/storage/biblioteca; una instancia de calidad alta descarga/importa a /mnt/storage/upgrade. Ambas deben usar una identidad común (ID de película para Radarr; serie, temporada y episodio para Sonarr). MediaSync conserva los payloads, normaliza rutas e identidades, empareja fuentes y permite solicitar una inspección. El worker crea una extracción temporal stream-copy de la pista castellana seleccionada; solo tras aprobación ejecuta el mux a staging.

El mapeador de eventos usa por defecto las raíces `/data/biblioteca` y `/data/upgrade` tal como aparecen en los payloads reales recibidos. Configura `MEDIASYNC_ARR_LIBRARY_ROOT` y `MEDIASYNC_ARR_UPGRADE_ROOT` si tus *Arr usan otros prefijos; se traducen a `/media/library` y `/media/upgrade`. No cambies las rutas de contenedores en producción sin revisar los Remote Path Mappings y el cliente de descargas.

El reemplazo está desactivado por defecto. Para habilitarlo, define `MEDIASYNC_REPLACE_ENABLED=true` y `MEDIASYNC_LIBRARY_READ_ONLY=false`, y recrea el worker. Configura además `MEDIASYNC_WORKER_UID`/`MEDIASYNC_WORKER_GID` con el UID/GID dueño de los archivos de biblioteca; el proceso exige esa coincidencia para conservar propiedad y grupo. Asegura permisos de escritura al worker y espacio libre para una copia temporal del candidato. El staging puede estar en otro filesystem: la copia temporal y los renombres se hacen junto al archivo destino para que el cambio sea atómico. Cada reemplazo aprobado crea un respaldo oculto junto al original y usa renombre atómico, con comprobación del hash del candidato y de que el original no cambió. El rescan de Radarr/Sonarr aún queda pendiente.

La prevalidación se solicita desde la web o la API y comprueba las rutas dentro de los montajes de origen de solo lectura. El worker escribe solo temporales y candidatos bajo `var/output`; nunca abre descargas crudas ni modifica las fuentes. RedSync opera desde el adaptador con opciones documentadas de la versión fijada. El audio sigue en stream-copy, así que AC3 no se recodifica.

## Seguridad y límites actuales

- El proceso del contenedor corre como usuario no root `mediasync` (UID/GID 10001).
- Los contenedores tienen filesystem de solo lectura salvo los volúmenes persistentes y `/tmp` temporal.
- La interfaz y API general no tienen autenticación; la pantalla `/settings` exige `MEDIASYNC_SETTINGS_PASSWORD`. Mantén el servicio en una LAN de confianza.
- `MEDIASYNC_WORKER_ENABLED` activa la cola. El worker inspecciona, extrae la pista castellana seleccionada sin recodificar y solicita un plan RedSync sin crear el MKV final. Tras `approve_sync`, crea un MKV en staging y verifica dimensiones, formato y presencia de pistas. Tras `approve_replace`, puede sustituir el archivo de biblioteca y guardar un respaldo.
- HTMX está referenciado desde CDN en la plantilla inicial. Los formularios siguen siendo HTML normal si el navegador no puede cargar esa biblioteca; se puede incluir HTMX local antes de desplegar en un entorno sin salida a Internet.
