# Contratos API / worker

## API inicial

- `GET /health` → estado de disponibilidad; `processing_enabled` permanece `false`.
- `GET /api/jobs` → lista de trabajos y estado.
- `GET /api/integrations/sources` y `GET /api/integrations/pairs` → fuentes normalizadas y agrupadas por identidad.
- `GET /` → resumen de bibliotecas, archivos, parejas, validaciones y estado de las cuatro instancias.
- `GET /radarr` → catálogo de películas agrupado por identidad externa con estado por instancia.
- `GET /sonarr` → catálogo de series con episodios agrupados por temporada y estado por instancia.
- `GET /settings` → opciones de instancias y umbral de calidad, protegido por HTTP Basic con `MEDIASYNC_SETTINGS_PASSWORD`.
- `POST /settings/connections`, `/settings/general` y `/settings/catalog-sync` → guardar URL/API key cifrada, cambiar altura mínima y sincronizar manualmente el catálogo. Las consultas externas solo usan `GET`.
- `POST /api/integrations/pairs/{media_key}/validate` → encola una prevalidación manual de solo lectura.
- `GET /api/integrations/validations` y `GET /api/integrations/validations/{id}` → estado e informe para revisión.
- `POST /api/jobs?reference_path=…&secondary_path=…` → registra un trabajo (`201`). No abre las rutas.
- `POST /jobs` → alta desde el formulario.
- `POST /jobs/{id}/decision` → registra `approve_sync`, `retry_sync`, `reject` o `approve_mux` cuando el trabajo espera decisión.

El futuro alta por lote debe ser atómica respecto a sus metadatos, devolver `batch_id` y los ids de cada trabajo, y nunca ejecutar tareas en la petición HTTP.

## Worker

En esta fase el worker solo consume pair_validations tras una solicitud API explícita. Comprueba rutas y ejecuta FFprobe/MediaInfo sobre montajes de solo lectura; guarda el informe en awaiting_review. El umbral mínimo se lee de la configuración persistente. No consume la tabla general jobs, no llama a RedSync y no multiplexa.

El muxer separa `build_plan` de `execute_approved_plan`: la segunda operación requiere un `approval_id` persistido y `preserve_all_source_tracks=true`. Toda transición debe comprobar el estado esperado y producir conflicto si otra decisión cambió el trabajo.

## Estados

`queued → inspecting → syncing → awaiting_review → queued` (tras decisión); `syncing → ready_for_approval → queued` (aprobación mux) → `muxing → completed`. Cualquier etapa puede terminar en `failed`; decisiones pueden llevar a `rejected`. `cancelled` queda reservado para futura API de cancelación.
