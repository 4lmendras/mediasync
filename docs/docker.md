# Despliegue Docker en Ubuntu Server

## Qué incluye

`Dockerfile` usa `python:3.12-slim-bookworm` como base común. La imagen final de API contiene solo Python y MediaSync. La variante `worker` añade FFmpeg/FFprobe, MKVToolNix, MediaInfo y RedSync `v0.2.2`. RedSync se compila desde el tag upstream fijado en una etapa de construcción Go y solo el binario y sus avisos de licencia pasan a la imagen final. Compose define ambos servicios, pero el worker va en un perfil opcional para que el despliegue normal no descargue ni arranque el contenedor multimedia hasta que haga falta:

- `api`: FastAPI/HTMX, con SQLite y datos persistentes montados.
- `worker`: servicio separado opcional (`worker` profile), limitado a inspecciones manuales de solo lectura; no consume trabajos de sincronización.

Debian Slim es una base más ligera que la imagen Ubuntu inicial, con glibc para mantener compatibilidad amplia con binarios Linux. Alpine puede reducir más el sistema base, pero usa musl; la documentación actual de RedSync no especifica compatibilidad musl, así que no lo elegimos antes de verificar el binario instalado. El tamaño final del worker estará dominado en gran parte por las herramientas multimedia.

La versión de RedSync puede cambiarse con `REDSYNC_VERSION` en `.env`, que por defecto apunta a `v0.2.2`. La build instala el binario en el worker; no implementa todavía llamadas desde MediaSync. Antes de escribir el adaptador, contrasta la ayuda y el resultado de `doctor` del binario dentro del contenedor con la documentación del tag fijado.

## Preparar y arrancar

Desde el directorio del proyecto, en un Ubuntu Server con Docker Engine y el complemento Compose ya instalado:

```sh
cp .env.example .env
mkdir -p var/data var/work var/output var/logs
sudo chown -R 10001:10001 var/data var/work var/output var/logs
docker compose up -d --build
```

Este modo construye y arranca solo la API ligera. Para incluir el worker opcional, que ejecutará únicamente las prevalidaciones manuales de solo lectura:

```sh
docker compose --profile worker up -d --build
```

Por defecto, la aplicación solo se publica en `127.0.0.1:8080` del host. `.env` permite ajustar `MEDIASYNC_BIND_IP` y `MEDIASYNC_BIND_PORT` (dirección y puerto del host), y `MEDIASYNC_PORT` (puerto de Uvicorn dentro del contenedor). Uvicorn escucha en `0.0.0.0` dentro del contenedor para recibir conexiones de Docker; la publicación se limita a la IP indicada en `MEDIASYNC_BIND_IP`. Para acceso LAN, usa la IP LAN asignada al servidor y limita el firewall a la subred local.

Para habilitar **Opciones**, define `MEDIASYNC_SETTINGS_PASSWORD` y una `MEDIASYNC_CREDENTIALS_KEY` de Fernet en `.env`. Genera la clave de cifrado una sola vez con:

```sh
python3 -c 'import base64,secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())'
```

Conserva la clave de cifrado junto a la copia de seguridad de `var/data`: las API keys configuradas desde la web se guardan cifradas en SQLite. La pantalla está protegida por HTTP Basic. Como el Compose publica HTTP, usa la pantalla solo desde una LAN de confianza o a través de un proxy HTTPS. En **Opciones** puedes guardar las URL y API keys de Radarr/Sonarr de biblioteca y upgrade; **Consultar catálogos ahora** realiza consultas de lectura y persiste un snapshot en SQLite. La API key vacía conserva la clave guardada; marca su casilla para borrarla.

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

Las instancias *Arr representan roles, no bibliotecas por idioma: la instancia existente administra /mnt/storage/biblioteca; una instancia de calidad alta descarga/importa a /mnt/storage/upgrade. Ambas deben usar una identidad común (ID de película para Radarr; serie, temporada y episodio para Sonarr). MediaSync conserva los payloads, normaliza rutas e identidades, empareja fuentes y permite solicitar la prevalidación de solo lectura. Los trabajos de sincronización aún no se crean.

El mapeador de eventos usa por defecto las raíces `/data/biblioteca` y `/data/upgrade` tal como aparecen en los payloads reales recibidos. Configura `MEDIASYNC_ARR_LIBRARY_ROOT` y `MEDIASYNC_ARR_UPGRADE_ROOT` si tus *Arr usan otros prefijos; se traducen a `/media/library` y `/media/upgrade`. No cambies las rutas de contenedores en producción sin revisar los Remote Path Mappings y el cliente de descargas.

El reemplazo de la película/episodio solo deberá ejecutarse tras la aprobación web, creando el resultado en staging en el mismo filesystem, preservando el archivo anterior como respaldo y usando un cambio atómico con comprobaciones de que el original no cambió. Esa operación y la actualización/rescan de Radarr/Sonarr aún no existen. Los montajes de medios permanecen en solo lectura y `replace_library_after_approval` queda en `false`.

El formulario manual actual guarda rutas como texto y no las abre. La prevalidación se solicita desde la web o la API y comprueba rutas dentro de los montajes de solo lectura. El worker no reclama trabajos generales; RedSync sigue instalado pero no se invoca.

## Seguridad y límites actuales

- El proceso del contenedor corre como usuario no root `mediasync` (UID/GID 10001).
- Los contenedores tienen filesystem de solo lectura salvo los volúmenes persistentes y `/tmp` temporal.
- La interfaz y API general no tienen autenticación; la pantalla `/settings` exige `MEDIASYNC_SETTINGS_PASSWORD`. Mantén el servicio en una LAN de confianza.
- `MEDIASYNC_WORKER_ENABLED` activa únicamente la cola de prevalidación de solo lectura. El worker no reclama trabajos de sincronización ni ejecuta RedSync o multiplexado.
- HTMX está referenciado desde CDN en la plantilla inicial. Los formularios siguen siendo HTML normal si el navegador no puede cargar esa biblioteca; se puede incluir HTMX local antes de desplegar en un entorno sin salida a Internet.
