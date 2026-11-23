# Implementación futura del adaptador RedSync

No se han implementado comandos ni flags de RedSync en `engines/redsync_engine.py`. La imagen opcional del worker compila desde el tag upstream `v0.2.2`, cuya [página de release](https://github.com/720pixel/RedSync/releases/tag/v0.2.2) es la referencia de versión y cuya [documentación versionada](https://github.com/720pixel/RedSync/blob/v0.2.2/README.md) documenta la CLI. El README upstream prescribe descargar el binario y consultar su ayuda y `doctor`; el Dockerfile construye desde fuente con el método oficial `make build` y conserva `LICENSE` y `NOTICE`.

El binario queda instalado en el worker, pero no se invoca desde MediaSync. Antes de implementar el adaptador, construir la imagen y cotejar la CLI que contiene con la documentación del tag fijado. Esto evita asumir que la versión empaquetada coincide sin haber inspeccionado el artefacto resultante.

Antes de implementar:

1. Construir la imagen worker con el tag fijado. Después consultar desde ese contenedor la ayuda (`-h`) y `doctor`, como indica la documentación versionada; por ejemplo, con `docker compose --profile worker run --rm worker /usr/local/bin/RedSync -h` y el equivalente terminado en `doctor`.
2. Fijar release/hash y documentar compatibilidad con el README y CHANGELOG de ese tag; comprobar el esquema JSON/eventos que esa release produce.
3. Verificar en un entorno de prueba controlado qué opciones permiten seleccionar audio y subtítulos del mismo secundario, escribir resultados en un directorio temporal y no multiplexar.
4. Añadir un `subprocess` con lista de argumentos, timeout, entorno controlado, cancelación y captura separada stdout/stderr. No usar `shell=True`.
5. Parsear resultados versionados y convertir confianza, verificación y muestras insuficientes en `awaiting_review` con evidencia accesible.
6. Validar con muestras sintéticas/no importantes antes de apuntar a biblioteca real. La primera fase del producto no debe ejecutar RedSync automáticamente.

La imagen no se ha construido en este workspace; por tanto, aún falta verificar el binario resultante dentro del contenedor antes de implementar el adaptador.
