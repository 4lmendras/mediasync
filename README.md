# MediaSync — esqueleto inicial

MediaSync consulta los catálogos de Radarr y Sonarr, captura webhooks, empareja fuentes y ofrece un flujo de validación manual. Inspecciona archivos con FFprobe/MediaInfo, identifica o pide elegir la pista castellana de biblioteca, la extrae sin recodificar y solicita un plan RedSync. Permite iniciar la sincronización con una aprobación explícita para generar un mux en staging y presenta sus verificaciones antes de una segunda aprobación para sustituir el archivo de biblioteca con respaldo. La sustitución está desactivada por defecto.

## Arquitectura

- `api`: FastAPI para trabajos, estado y decisión manual.
- `worker`: proceso independiente supervisado por systemd o Docker Compose.
- `database`: SQLite para estados, lotes, eventos y decisiones.
- `engines.redsync`: adaptador encapsulado a la CLI documentada de RedSync v0.2.2; primero ejecuta dry-run y solo muxea tras aprobación.
- services: inspección, mux aprobado en staging, comprobaciones de pistas/resolución y sustitución con respaldo tras aprobación explícita.
- integrations: consultas GET a las API de Radarr/Sonarr y cifrado local de sus API keys.
- `web`: resumen general y submenús Radarr/Sonarr; series desplegables por episodio y opciones de conexiones.
- Fuentes: `/mnt/storage/biblioteca` (versión actual con castellano) y `/mnt/storage/upgrade` (importación HD temporal), montadas como `/media/library` y `/media/upgrade` dentro de los contenedores.

Los casos que requieren revisión quedan en `awaiting_review`. Se necesitan dos decisiones web: aprobar el mux a staging y, tras revisar la salida, aprobar el reemplazo. Se conservan todas las pistas del video de upgrade, la pista de audio seleccionada de biblioteca y los subtítulos de esa misma fuente. El audio se extrae por stream-copy; AC3 mantiene su codec. Si alguna futura operación requiere recodificación, deberá añadir otra pista sin sustituir el original.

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

El worker procesa solicitudes manuales, hace dry-run de RedSync y espera decisiones. Con `MEDIASYNC_REPLACE_ENABLED=false` no sustituye archivos. Los muxes aprobados crean un candidato bajo `var/output`; el reemplazo requiere una segunda aprobación y habilitar explícitamente el montaje de biblioteca en escritura.

La pantalla **Opciones** permite configurar las cuatro instancias (Radarr/Sonarr, biblioteca/upgrade) y actualizar sus catálogos manualmente. Crea `MEDIASYNC_SETTINGS_PASSWORD` y `MEDIASYNC_CREDENTIALS_KEY` en `.env`. Para generar una clave Fernet con Python estándar:

```sh
python3 -c 'import base64,secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())'
```

Conserva esa clave: las API keys quedan cifradas en SQLite y no se pueden descifrar sin ella. La contraseña protege las opciones mediante HTTP Basic; si accedes desde otros equipos, usa la interfaz solo en una LAN de confianza o detrás de HTTPS.

## Arranque de desarrollo

Consulta `docs/installation.md`. La configuración activa debe copiarse desde `config/settings.example.yaml` y revisarse en el servidor. La interfaz se enlaza inicialmente a `127.0.0.1`; para acceso LAN, configura una IP de interfaz LAN concreta y una regla de firewall limitada a la subred local. No expongas el servidor directamente a Internet.

La API captura y normaliza importaciones, consulta catálogos y registra decisiones manuales de validación, mux y reemplazo. Consulta `docs/upgrade-workflow.md` para los pasos y condiciones de habilitación.

## Dependencias externas

El worker usa FFprobe/MediaInfo para inspección, RedSync para dry-run/mux aprobado y FFprobe para revisar la salida. MKVToolNix forma parte de las dependencias de RedSync. La versión fijada y sus opciones están encapsuladas en el adaptador.
