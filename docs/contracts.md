# Contratos API / worker

## API inicial

- `GET /health` → estado de disponibilidad; `processing_enabled` permanece `false`.
- `GET /api/jobs` → lista de trabajos y estado.
- `POST /api/jobs?reference_path=…&secondary_path=…` → registra un trabajo (`201`). No abre las rutas.
- `GET /` → dashboard HTMX.
- `POST /jobs` → alta desde el formulario.
- `POST /jobs/{id}/decision` → registra `approve_sync`, `retry_sync`, `reject` o `approve_mux` cuando el trabajo espera decisión.

El futuro alta por lote debe ser atómica respecto a sus metadatos, devolver `batch_id` y los ids de cada trabajo, y nunca ejecutar tareas en la petición HTTP.

## Worker

Consume `JobRepository.claim_next()`, publica `ProgressEvent` y llama a `SyncEngine`. `SyncAssessment` distingue `accepted`, `review` y `failed`. La información específica de RedSync se preserva en `summary` para auditarla; la política de aceptación vive en el validador de MediaSync, no en la plantilla web.

El muxer separa `build_plan` de `execute_approved_plan`: la segunda operación requiere un `approval_id` persistido y `preserve_all_source_tracks=true`. Toda transición debe comprobar el estado esperado y producir conflicto si otra decisión cambió el trabajo.

## Estados

`queued → inspecting → syncing → awaiting_review → queued` (tras decisión); `syncing → ready_for_approval → queued` (aprobación mux) → `muxing → completed`. Cualquier etapa puede terminar en `failed`; decisiones pueden llevar a `rejected`. `cancelled` queda reservado para futura API de cancelación.
