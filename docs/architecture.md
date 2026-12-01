# Arquitectura y flujo

```text
Navegador LAN → FastAPI/HTMX → SQLite ← worker (systemd o Docker)
                                  ↓
                      adaptadores externos (futuro)
```

1. API recibe solicitudes individuales o lotes; guarda metadatos y estado `queued`.
2. Worker reclama una fila con transacción SQLite (`BEGIN IMMEDIATE`) para evitar que dos workers tomen el mismo trabajo.
3. Inspección e informe de sincronización ocurrirán fuera del proceso API.
4. Evidencia insuficiente o resultado dudoso → `awaiting_review`; el worker espera.
5. La decisión web se guarda en `decisions` con actor, fecha y nota; solo una transición permitida reanuda el flujo.
6. La salida preparada pasa a `ready_for_approval`. Multiplexar exige aprobación explícita y un plan que preserve todas las pistas originales.
7. Salida, informe y procedencia se registrarán juntos. Una eventual pista recodificada se añadirá como alternativa, conservando el AC3 original.

Las tablas `jobs`, `batches`, `events` y `decisions` son el contrato persistente inicial. Para lotes se crea un `batch_id` común y cada elemento conserva estado y decisión propios.

El worker consume solicitudes y aprobaciones manuales. Inspecciona fuentes, propone o requiere selección de una pista castellana, extrae esa pista por stream-copy a staging temporal, ejecuta RedSync en dry-run y solo muxea tras aprobación. La biblioteca permanece montada en solo lectura hasta la aprobación separada de reemplazo.
