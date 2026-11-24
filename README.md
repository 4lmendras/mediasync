# MediaSync — esqueleto inicial

Base de proyecto para Ubuntu Server. El flujo de biblioteca queda configurado como dos fuentes de solo lectura (`biblioteca` y `upgrade`); esta entrega ya captura webhooks Radarr/Sonarr en SQLite y normaliza las importaciones observadas, pero todavía **no evalúa calidad, empareja fuentes, procesa ni sustituye medios**.

## Arquitectura

- `api`: FastAPI para trabajos, estado y decisión manual.
- `worker`: proceso independiente supervisado por systemd o Docker Compose.
- `database`: SQLite para estados, lotes, eventos y decisiones.
- `engines.redsync`: frontera encapsulada; no contiene llamadas ni flags inventados.
- `services`: contratos de inspección, validación y multiplexado aún no implementados.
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
├── src/mediasync/{api,core,database,engines,services,web,workers}/
├── var/{data,incoming,work,output,logs}/   # directorios vacíos, ignorados por git
├── pyproject.toml
└── .env.example
```

El host de escucha viene ligado a loopback; para acceder desde LAN, cambia `MEDIASYNC_HOST` en la unidad API a la dirección LAN asignada al servidor y limita el firewall a la subred local.

## Arranque con Docker

Consulta `docs/docker.md`. Compose usa Debian Slim para la API y define el worker multimedia como servicio separado opcional. Ese worker compila e incluye RedSync `v0.2.2`. SQLite, temporales, resultados y logs quedan en `var/` del proyecto. Las fuentes de medios se configuran con `MEDIASYNC_LIBRARY_HOST` y `MEDIASYNC_UPGRADE_HOST` en `.env`; el puerto se publica por defecto solo en loopback.

El worker permanece inactivo y no reclama ni modifica trabajos. Aunque RedSync está dentro de la imagen del worker, el adaptador de MediaSync no lo invoca todavía.

## Arranque de desarrollo

Consulta `docs/installation.md`. La configuración activa debe copiarse desde `config/settings.example.yaml` y revisarse en el servidor. La interfaz se enlaza inicialmente a `127.0.0.1`; para acceso LAN, configura una IP de interfaz LAN concreta y una regla de firewall limitada a la subred local. No expongas el servidor directamente a Internet.

El API actual es un armazón: crea y enumera registros, pero aún no acepta ni analiza archivos. Los endpoints de decisión están diseñados para registrar la elección y reanudar; el multiplexado y RedSync permanecen sin implementar.

## Dependencias externas

La imagen del worker incorpora FFmpeg/FFprobe, MKVToolNix, MediaInfo y RedSync `v0.2.2`, pero esta entrega no los invoca. Sigue `docs/redsync-adapter.md` antes de implementar la integración.
