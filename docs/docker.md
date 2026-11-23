# Despliegue Docker en Ubuntu Server

## Qué incluye

`Dockerfile` usa `python:3.12-slim-bookworm` como base común. La imagen final de API contiene solo Python y MediaSync. La variante `worker` añade FFmpeg/FFprobe, MKVToolNix, MediaInfo y RedSync `v0.2.2`. RedSync se compila desde el tag upstream fijado en una etapa de construcción Go y solo el binario y sus avisos de licencia pasan a la imagen final. Compose define ambos servicios, pero el worker va en un perfil opcional para que el despliegue normal no descargue ni arranque el contenedor multimedia hasta que haga falta:

- `api`: FastAPI/HTMX, con SQLite y datos persistentes montados.
- `worker`: proceso separado, opcional (`worker` profile), actualmente en espera y con consumo de trabajos deshabilitado.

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

Este modo construye y arranca solo la API ligera. Para incluir también el servicio worker opcional (que seguirá inactivo en este esqueleto):

```sh
docker compose --profile worker up -d --build
```

Por defecto, la aplicación solo se publica en `127.0.0.1:8080` del host. Para acceso LAN, cambia `MEDIASYNC_BIND_IP` en `.env` por la IP LAN asignada al servidor; después limita el firewall a la subred local. La dirección del host queda explícita para no abrir accidentalmente el puerto en todas las interfaces.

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

No se monta ninguna biblioteca multimedia en esta configuración inicial, ya que aún no existe procesamiento real ni se han definido rutas. Cuando se implemente, se añadirá un bind mount explícito de la ruta elegida por el usuario, de solo lectura para las fuentes y con una zona separada para temporales y salidas.

El formulario actual guarda las rutas como texto; no comprueba que existan ni las abre. El binario RedSync queda instalado, pero el formulario no lo ejecuta. No actives procesamiento al habilitar el worker hasta que estén implementados y revisados el adaptador, inspección, aprobaciones y multiplexado.

## Seguridad y límites actuales

- El proceso del contenedor corre como usuario no root `mediasync` (UID/GID 10001).
- Los contenedores tienen filesystem de solo lectura salvo los volúmenes persistentes y `/tmp` temporal.
- La API no tiene autenticación todavía; mantenla en una LAN de confianza.
- `MEDIASYNC_WORKER_ENABLED` no activa procesamiento en esta versión; el worker seguirá negándose a consumir trabajos.
- HTMX está referenciado desde CDN en la plantilla inicial. Los formularios siguen siendo HTML normal si el navegador no puede cargar esa biblioteca; se puede incluir HTMX local antes de desplegar en un entorno sin salida a Internet.
