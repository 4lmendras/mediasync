# MediaSync — esqueleto inicial

Base de proyecto para Ubuntu Server. MediaSync captura webhooks Radarr/Sonarr, normaliza y empareja fuentes y ofrece una prevalidación solicitada manualmente, solo de lectura. Aún no sincroniza pistas ni sustituye archivos.

## Arquitectura

- `api`: FastAPI para trabajos, estado y decisión manual.
- `worker`: proceso independiente supervisado por systemd o Docker Compose.
- `database`: SQLite para estados, lotes, eventos y decisiones.
- `engines.redsync`: frontera encapsulada; no contiene llamadas ni flags inventados.
- services: prevalidación multimedia de solo lectura; el validador de sincronía y el multiplexor siguen pendientes.
- `web`: interfaz HTMX inicial para consultar estados y resolver revisiones.
- Fuentes: `/mnt/storage/biblioteca` (versión actual con castellano) y `/mnt/storage/upgrade` (importación HD temporal), montadas como `/media/library` y `/media/upgrade` dentro de los contenedores.

El diseño prevé que los trabajos dudosos transiten a `awaiting_review` y que el worker espere una decisión explícita. El multiplexado requerirá aprobación y conservará las pistas originales. Una recodificación nunca debe reemplazar silenciosamente la pista AC3 de entrada.

## Estructura

```text
mediasync/
├── config/settings.example.yaml
├── Dockerfile
├── compose.yaml
├── docs/{architecture,contracts,installation,redsync-adapter,upgrade-workflow}.md
├── systemd/{mediasync-api,mediasync-worker}.service
├── src/mediasync/{api,core,database,engines,integrations,services,web,workers}/
├── var/{data,incoming,work,output,logs}/   # directorios vacíos, ignorados por git
├── pyproject.toml
└── .env.example
```

El host de escucha viene ligado a loopback; para acceder desde LAN, cambia `MEDIASYNC_HOST` en la unidad API a la dirección LAN asignada al servidor y limita el firewall a la subred local.

## Arranque con Docker

Consulta `docs/docker.md`. Compose usa Debian Slim para la API y define el worker multimedia como servicio separado opcional. Ese worker compila e incluye RedSync `v0.2.2`. SQLite, temporales, resultados y logs quedan en `var/` del proyecto. Las fuentes de medios se configuran con `MEDIASYNC_LIBRARY_HOST` y `MEDIASYNC_UPGRADE_HOST` en `.env`; el puerto se publica por defecto solo en loopback.

El worker puede ejecutar prevalidaciones solicitadas manualmente en modo de solo lectura. No reclama trabajos de sincronización ni modifica archivos. RedSync está dentro de la imagen, pero el adaptador de MediaSync no lo invoca.

## Arranque de desarrollo

Consulta `docs/installation.md`. La configuración activa debe copiarse desde `config/settings.example.yaml` y revisarse en el servidor. La interfaz se enlaza inicialmente a `127.0.0.1`; para acceso LAN, configura una IP de interfaz LAN concreta y una regla de firewall limitada a la subred local. No expongas el servidor directamente a Internet.

La API captura y normaliza importaciones de Radarr/Sonarr y ofrece prevalidaciones manuales de solo lectura; la sincronización de pistas y el multiplexado siguen sin implementar.

## Dependencias externas

El worker usa FFprobe y MediaInfo para prevalidaciones de solo lectura. RedSync y MKVToolNix están instalados pero todavía no se invocan desde MediaSync; sigue docs/redsync-adapter.md antes de implementar su adaptador.
