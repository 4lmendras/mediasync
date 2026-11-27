# Instalación inicial en Ubuntu Server

## Prerrequisitos

Ubuntu Server con Python 3.10+, usuario de servicio dedicado y acceso SSH. Las rutas de medios se definirán localmente más adelante; esta entrega no presupone montajes ni permisos. Este método de instalación manual no instala herramientas multimedia; para la imagen que ya las incluye, consulta `docker.md`.

## Preparar aplicación

Desde el directorio de proyecto, crea un virtualenv, instala el proyecto y sus dependencias declaradas, copia `config/settings.example.yaml` como `config/settings.yaml` y edita `app.bind_host` con la IP LAN del servidor. Crea los directorios de datos con propietario dedicado. Conserva el SQLite y el directorio de trabajo en almacenamiento persistente con copia de seguridad.

Ejemplo de comandos para adaptar manualmente:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e .
```

Configura `MEDIASYNC_DB` con la ruta absoluta del SQLite para servicios systemd. No expongas el puerto fuera de la LAN; aplica firewall por subred y reserva DHCP/IP estable. Esta plantilla no implementa autenticación, por lo que mantenla en una red de confianza hasta añadir autenticación.

## Servicios

Instala las unidades de `systemd/` en `/etc/systemd/system/`, ajusta usuario, grupo y `WorkingDirectory` a la ruta de despliegue, configura `MEDIASYNC_HOST` con una IP LAN concreta y revisa permisos. El servicio systemd del worker permanece deshabilitado por defecto; si se habilita, su implementación actual solo inspecciona prevalidaciones manuales y no reclama trabajos de sincronización. Para Docker, usa `docs/docker.md`.

## Verificación de herramientas (fase posterior)

Consultar las versiones instaladas de `ffmpeg`, `ffprobe`, `mkvmerge`, `mkvextract` y `mediainfo`. Para RedSync, seguir `redsync-adapter.md` y verificar CLI/documentación de la release instalada antes de implementar el adaptador.
